#!/usr/bin/env python3
"""Flag propagation latency benchmark.

Measures end-to-end flag change propagation latency:

    control plane PATCH /api/flags/{key}/rollout
        -> flag-config event published (Kafka in prod, in-process bus in sandbox)
        -> streaming gateway applies the event
        -> an SSE client on the gateway's /stream/config sees the delta

For each sample the benchmark records the time from just before the PATCH
until the matching delta (same configVersion AND rollout percentage)
arrives on the gateway SSE stream, then reports p50/p95/p99, mean, min,
max, sample counts and misses.

Modes:
- ``compose`` (default): the real Docker Compose stack. The gateway
  consumes flag-config-events from Kafka. Run it as the ``benchmark``
  service in ``docker-compose.benchmark.yml`` (or from any host that can
  reach the services).
- ``sandbox-relay``: the sandbox profile (H2 + in-process bus, no
  Docker/Kafka). Java processes cannot open outbound TCP in the Muse
  sandbox, so the gateway cannot subscribe to the control plane directly;
  this mode has the benchmark itself relay each event from the control
  plane's ``/internal/config-events`` SSE feed to the gateway's
  ``/internal/events`` ingress — the same ``applyEvent`` path the Kafka
  consumer uses. The relay hop is part of the measured latency and is
  disclosed in the results; this mode measures the two services' real
  code paths, not the Kafka transport.

Usage:
    python3 propagation_bench.py --mode compose --samples 30
    python3 propagation_bench.py --mode sandbox-relay --samples 30 --out results/

Exit code: 0 if every sample was observed, 1 if any sample timed out
(misses are reported, never silently dropped), 2 on setup failure.

Standard library only — no dependencies, runs anywhere Python 3.11+ does.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

DEFAULT_CP_URL = "http://localhost:8080"
DEFAULT_GW_URL = "http://localhost:8081"


def http_json(method, url, body=None, timeout=10):
    """One HTTP call. Returns (status, parsed JSON or None)."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode()
            return resp.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        return e.code, None


def percentile(sorted_values, p):
    """Nearest-rank percentile (p in 0..100) over an already-sorted list."""
    if not sorted_values:
        return None
    rank = math.ceil(p / 100 * len(sorted_values))
    return sorted_values[max(0, min(rank, len(sorted_values)) - 1)]


class SSEWatcher(threading.Thread):
    """Reads one SSE stream in a background thread, dispatching events.

    Subclasses implement ``on_event(name, data, arrival)``. ``ready`` is
    set once the HTTP connection is established (headers received).
    """

    def __init__(self, url, name):
        super().__init__(daemon=True, name=name)
        self.url = url
        self.ready = threading.Event()
        self.error = None

    def on_event(self, name, data, arrival):
        raise NotImplementedError

    def run(self):
        try:
            req = urllib.request.Request(self.url, headers={"Accept": "text/event-stream"})
            with urllib.request.urlopen(req, timeout=3600) as resp:
                self.ready.set()
                event_name, data_lines = "message", []
                while True:
                    line = resp.readline().decode("utf-8", "replace")
                    if line == "":  # stream closed
                        return
                    line = line.rstrip("\r\n")
                    if line == "":
                        if data_lines:
                            self.on_event(event_name, "\n".join(data_lines), time.perf_counter())
                        event_name, data_lines = "message", []
                    elif line.startswith(":"):
                        continue  # comment / heartbeat
                    elif line.startswith("event:"):
                        event_name = line[len("event:"):].strip()
                    elif line.startswith("data:"):
                        data_lines.append(line[len("data:"):].lstrip())
        except Exception as e:  # noqa: BLE001 - a dead stream is a benchmark miss, not a crash
            self.error = e


class GatewayObserver(SSEWatcher):
    """Watches the gateway SSE stream for flag-config deltas."""

    def __init__(self, gateway_url):
        super().__init__(gateway_url.rstrip("/") + "/stream/config", "gateway-sse")
        self._cond = threading.Condition()
        self.best_version = -1
        self.seen = {}  # configVersion -> (arrival_perf_counter, rollout_pct)

    def on_event(self, name, data, arrival):
        try:
            payload = json.loads(data)
        except (json.JSONDecodeError, TypeError):
            return
        if name == "snapshot":
            version = payload.get("configVersion")
            flags = {f["key"]: f.get("fallthroughPercentage") for f in payload.get("flags", [])}
        elif name == "flag-config":
            version = payload.get("configVersion")
            flag = payload.get("flag") or {}
            flags = {payload.get("flagKey"): flag.get("fallthroughPercentage")}
        else:
            return
        if version is None:
            return
        with self._cond:
            self.seen.setdefault(int(version), (arrival, flags))
            self.best_version = max(self.best_version, int(version))
            self._cond.notify_all()

    def wait_for(self, version, rollout_pct, timeout):
        """Block until a delta with this version AND rollout is seen."""
        deadline = time.perf_counter() + timeout
        with self._cond:
            while True:
                for ver, (arrival, flags) in self.seen.items():
                    if ver >= version and rollout_pct in flags.values():
                        return arrival
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    return None
                self._cond.wait(timeout=remaining)


class ControlPlaneEventRelay(SSEWatcher):
    """Sandbox-relay mode: forward CP config events to the gateway ingress.

    Used only when the gateway cannot subscribe to the control plane
    itself (sandbox profile). The POST goes through the gateway's
    ``/internal/events`` endpoint, i.e. the same ``applyEvent`` path the
    Kafka consumer uses in production.
    """

    def __init__(self, control_plane_url, gateway_url):
        super().__init__(control_plane_url.rstrip("/") + "/internal/config-events",
                         "cp-event-relay")
        self.ingress_url = gateway_url.rstrip("/") + "/internal/events"
        self.relayed = 0
        self.failed = 0

    def on_event(self, name, data, arrival):
        if name != "flag-config":
            return
        try:
            event = json.loads(data)
        except (json.JSONDecodeError, TypeError):
            self.failed += 1
            return
        status, _ = http_json("POST", self.ingress_url, event, timeout=10)
        if status and 200 <= status < 300:
            self.relayed += 1
        else:
            self.failed += 1


def wait_for_service(label, url, wait_secs):
    deadline = time.perf_counter() + wait_secs
    while True:
        status, _ = http_json("GET", url, timeout=5)
        if status == 200:
            return True
        if time.perf_counter() >= deadline:
            print(f"ERROR: {label} did not become ready at {url} within {wait_secs}s",
                  file=sys.stderr)
            return False
        time.sleep(2)


def ensure_flag(cp_url, flag_key):
    """Create the benchmark flag if it does not exist yet."""
    status, _ = http_json("GET", f"{cp_url}/api/flags/{flag_key}", timeout=10)
    if status == 200:
        return
    status, _ = http_json("POST", f"{cp_url}/api/flags", {
        "key": flag_key, "enabled": True, "fallthroughPercentage": 10,
    }, timeout=10)
    if status not in (200, 201):
        raise RuntimeError(f"could not create flag {flag_key!r} (HTTP {status})")


def run_benchmark(args):
    cp_url = args.control_plane_url.rstrip("/")
    gw_url = args.gateway_url.rstrip("/")
    if not wait_for_service("control plane", f"{cp_url}/api/config/snapshot", args.wait_secs):
        return None
    if not wait_for_service("gateway", f"{gw_url}/api/config", args.wait_secs):
        return None
    ensure_flag(cp_url, args.flag_key)

    observer = GatewayObserver(gw_url)
    observer.start()
    relay = None
    if args.mode == "sandbox-relay":
        relay = ControlPlaneEventRelay(cp_url, gw_url)
        relay.start()
    if not observer.ready.wait(timeout=30):
        raise RuntimeError("gateway SSE stream did not open")
    if relay is not None:
        # Primer: the control plane's /internal/config-events feed only
        # flushes HTTP headers when the first event is sent, so a client
        # connecting to a quiet feed blocks in urlopen until an event
        # happens. Generate one event first, then wait for the relay to
        # come up. (The service also now sends an initial SSE comment on
        # subscribe; prebuilt jars predate that fix, hence the primer.)
        http_json("PATCH", f"{cp_url}/api/flags/{args.flag_key}/rollout",
                  {"percentage": 10.0, "actor": "benchmark-primer"}, timeout=10)
        if not relay.ready.wait(timeout=30):
            raise RuntimeError("control plane event feed did not open")

    samples = []

    def one_sample(i, pct, record=True):
        """One PATCH -> wait-for-delta measurement. Appends only if record."""
        entry = {"sample": i, "latency_ms": None, "target_version": None, "reason": None}
        t0 = time.perf_counter()
        status, _ = http_json("PATCH", f"{cp_url}/api/flags/{args.flag_key}/rollout",
                              {"percentage": pct, "actor": "benchmark"}, timeout=10)
        if status != 200:
            entry["reason"] = f"PATCH failed (HTTP {status})"
        else:
            _, snap = http_json("GET", f"{cp_url}/api/config/snapshot", timeout=10)
            target_version = (snap or {}).get("configVersion")
            if target_version is None:
                entry["reason"] = "no configVersion in snapshot"
            else:
                entry["target_version"] = int(target_version)
                arrival = observer.wait_for(int(target_version), pct, args.timeout)
                if arrival is None:
                    entry["reason"] = "timeout"
                else:
                    entry["latency_ms"] = round((arrival - t0) * 1000, 2)
        if record:
            samples.append(entry)
        return entry

    for w in range(args.warmup):
        one_sample(f"warmup-{w}", 90.0 if w % 2 == 0 else 10.0, record=False)
    for i in range(args.samples):
        pct = 90.0 if i % 2 == 0 else 10.0  # alternate so every PATCH is a real change
        entry = one_sample(i, pct)
        print(f"  sample {i}: {entry['latency_ms']} ms" if entry["latency_ms"] is not None
              else f"  sample {i}: MISS ({entry['reason']})")
    return samples, (relay.relayed, relay.failed) if relay else None


def summarize(samples):
    observed = sorted(s["latency_ms"] for s in samples if s["latency_ms"] is not None)
    misses = [s for s in samples if s["latency_ms"] is None]
    stats = {
        "attempted": len(samples),
        "observed": len(observed),
        "misses": len(misses),
        "miss_reasons": sorted({s["reason"] for s in misses if s["reason"]}),
        "min_ms": observed[0] if observed else None,
        "max_ms": observed[-1] if observed else None,
        "mean_ms": round(sum(observed) / len(observed), 2) if observed else None,
        "p50_ms": percentile(observed, 50),
        "p95_ms": percentile(observed, 95),
        "p99_ms": percentile(observed, 99),
    }
    return stats


def write_results(out_dir, mode, args, samples, stats, relay_counts):
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    notes = {
        "compose": "Real stack: control plane -> Kafka topic flag-config-events "
                   "-> gateway Kafka consumer -> SSE. No relay; the measured "
                   "latency is the production propagation path.",
        "sandbox-relay": "Sandbox profile (H2 + in-process bus, no Kafka/Docker). "
                         "The benchmark relayed each event from the control "
                         "plane's /internal/config-events SSE feed to the "
                         "gateway's /internal/events ingress because Java "
                         "processes cannot open outbound TCP in the authoring "
                         "sandbox. Measured latency INCLUDES the relay hop; "
                         "it is NOT a Kafka propagation number.",
    }[mode]
    doc = {
        "benchmark": "flag propagation latency (control-plane PATCH -> gateway SSE delta)",
        "mode": mode,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "control_plane_url": args.control_plane_url,
        "gateway_url": args.gateway_url,
        "flag_key": args.flag_key,
        "samples_requested": args.samples,
        "warmup_samples": args.warmup,
        "per_sample_timeout_s": args.timeout,
        "relay": ({"relayed_events": relay_counts[0], "failed_relays": relay_counts[1]}
                  if relay_counts is not None else None),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
        },
        "notes": notes,
        "stats": stats,
        "samples": samples,
    }
    json_path = os.path.join(out_dir, f"propagation-{mode}-{stamp}.json")
    with open(json_path, "w") as f:
        json.dump(doc, f, indent=2)
    md_lines = [
        f"# Flag propagation latency — {mode}",
        "",
        f"Generated {doc['generated_at_utc']} (UTC). Flag `{args.flag_key}`, "
        f"{args.samples} samples, {args.timeout}s per-sample timeout.",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| attempted | {stats['attempted']} |",
        f"| observed | {stats['observed']} |",
        f"| misses | {stats['misses']} |",
        f"| min | {stats['min_ms']} ms |" if stats["min_ms"] is not None else "| min | — |",
        f"| mean | {stats['mean_ms']} ms |" if stats["mean_ms"] is not None else "| mean | — |",
        f"| p50 | {stats['p50_ms']} ms |" if stats["p50_ms"] is not None else "| p50 | — |",
        f"| p95 | {stats['p95_ms']} ms |" if stats["p95_ms"] is not None else "| p95 | — |",
        f"| p99 | {stats['p99_ms']} ms |" if stats["p99_ms"] is not None else "| p99 | — |",
        f"| max | {stats['max_ms']} ms |" if stats["max_ms"] is not None else "| max | — |",
        "",
        f"Notes: {notes}",
        "",
        f"Full per-sample data: `{os.path.basename(json_path)}`",
        "",
    ]
    md_path = os.path.join(out_dir, f"propagation-{mode}-{stamp}.md")
    with open(md_path, "w") as f:
        f.write("\n".join(md_lines))
    return json_path, md_path


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mode", choices=["compose", "sandbox-relay"],
                        default="compose")
    parser.add_argument("--control-plane-url", default=DEFAULT_CP_URL)
    parser.add_argument("--gateway-url", default=DEFAULT_GW_URL)
    parser.add_argument("--flag-key", default="bench-flag")
    parser.add_argument("--samples", type=int, default=30)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=10.0,
                        help="seconds to wait for a delta per sample")
    parser.add_argument("--wait-secs", type=float, default=120,
                        help="seconds to wait for services to become ready")
    parser.add_argument("--out", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "results"))
    args = parser.parse_args()
    print(f"Propagation benchmark [{args.mode}]: {args.samples} samples, "
          f"flag={args.flag_key}, cp={args.control_plane_url}, gw={args.gateway_url}")
    try:
        result = run_benchmark(args)
    except RuntimeError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if result is None:
        return 2
    samples, relay_counts = result
    stats = summarize(samples)
    json_path, md_path = write_results(args.out, args.mode, args, samples,
                                       stats, relay_counts)
    print(f"observed {stats['observed']}/{stats['attempted']} "
          f"(misses: {stats['misses']})")
    for key in ("min_ms", "mean_ms", "p50_ms", "p95_ms", "p99_ms", "max_ms"):
        print(f"  {key}: {stats[key]} ms")
    print(f"results: {json_path}\n         {md_path}")
    return 0 if stats["misses"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
