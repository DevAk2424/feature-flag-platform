#!/usr/bin/env python3
"""SSE fan-out benchmark.

Measures how long it takes for ONE flag-config update to reach N
concurrent subscribers on the streaming gateway's SSE stream
(/stream/config):

    open N SSE subscribers on the gateway
    control-plane PATCH /api/flags/{key}/rollout
        -> flag-config event (Kafka in prod, in-process bus in sandbox)
        -> gateway applies the event
        -> all N subscribers receive the delta

For each subscriber the arrival latency is measured from just before the
PATCH until that subscriber's stream delivers the matching delta (same
configVersion AND rollout percentage). Reported: per-subscriber p50/p95,
and the fan-out time — the latency of the SLOWEST subscriber, i.e. how
long until every subscriber has the new config.

Modes (same as propagation_bench.py):
- ``compose``: real Docker Compose stack; the gateway consumes
  flag-config-events from Kafka.
- ``sandbox-relay``: the benchmark relays each event from the control
  plane's /internal/config-events SSE feed to the gateway's
  /internal/events ingress, because Java processes cannot open outbound
  TCP in the authoring sandbox. The relay hop is part of the measured
  latency and is disclosed in the results.

Usage:
    python3 fanout_bench.py --mode sandbox-relay --subscribers 25 --samples 10
    python3 fanout_bench.py --mode sandbox-relay --subscribers 10,25,50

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
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from propagation_bench import (  # noqa: E402
    ControlPlaneEventRelay,
    GatewayObserver,
    ensure_flag,
    http_json,
    percentile,
    wait_for_service,
)

DEFAULT_CP_URL = "http://localhost:8080"
DEFAULT_GW_URL = "http://localhost:8081"


class FanoutObserver(GatewayObserver):
    """One SSE subscriber. Arrival is read from the shared ``seen`` map
    (``wait_for(version, pct, timeout=0)``), so a delta that arrives
    before the sample arms its target is still counted."""

    def __init__(self, gateway_url, idx):
        super().__init__(gateway_url)
        self.name = f"fanout-sub-{idx}"


def run_fanout(args, n_subscribers, relay):
    cp_url = args.control_plane_url.rstrip("/")
    gw_url = args.gateway_url.rstrip("/")
    observers = [FanoutObserver(gw_url, i) for i in range(n_subscribers)]
    for obs in observers:
        obs.start()
    for obs in observers:
        if not obs.ready.wait(timeout=30):
            raise RuntimeError("an SSE subscriber failed to connect")
    ensure_flag(cp_url, args.flag_key)

    samples = []

    def one_sample(i, pct, record=True):
        entry = {"sample": i, "subscribers": n_subscribers,
                 "latencies_ms": [], "misses": 0, "fanout_ms": None}
        t0 = time.perf_counter()
        status, _ = http_json("PATCH", f"{cp_url}/api/flags/{args.flag_key}/rollout",
                              {"percentage": pct, "actor": "fanout-benchmark"}, timeout=10)
        if status != 200:
            entry["misses"] = n_subscribers
            if record:
                samples.append(entry)
            return entry
        _, snap = http_json("GET", f"{cp_url}/api/config/snapshot", timeout=10)
        target_version = (snap or {}).get("configVersion")
        if target_version is None:
            entry["misses"] = n_subscribers
            if record:
                samples.append(entry)
            return entry
        deadline = time.perf_counter() + args.timeout
        arrivals = {}
        while len(arrivals) < len(observers) and time.perf_counter() < deadline:
            for obs in observers:
                if obs in arrivals:
                    continue
                hit = obs.wait_for(int(target_version), pct, timeout=0)
                if hit is not None:
                    arrivals[obs] = hit
            if len(arrivals) < len(observers):
                time.sleep(0.005)
        for obs in observers:
            if obs in arrivals:
                entry["latencies_ms"].append(round((arrivals[obs] - t0) * 1000, 2))
            else:
                entry["misses"] += 1
        if entry["latencies_ms"]:
            entry["fanout_ms"] = max(entry["latencies_ms"])
        if record:
            samples.append(entry)
        return entry

    for w in range(args.warmup):
        one_sample(f"warmup-{w}", 90.0 if w % 2 == 0 else 10.0, record=False)
    for i in range(args.samples):
        pct = 90.0 if i % 2 == 0 else 10.0
        entry = one_sample(i, pct)
        print(f"  [{n_subscribers} subs] sample {i}: fan-out "
              f"{entry['fanout_ms']} ms, misses {entry['misses']}")
    return samples


def summarize(samples):
    all_lat = sorted(v for s in samples for v in s["latencies_ms"])
    fanouts = sorted(s["fanout_ms"] for s in samples if s["fanout_ms"] is not None)
    return {
        "samples": len(samples),
        "subscribers": samples[0]["subscribers"] if samples else None,
        "total_misses": sum(s["misses"] for s in samples),
        "per_subscriber_p50_ms": percentile(all_lat, 50),
        "per_subscriber_p95_ms": percentile(all_lat, 95),
        "per_subscriber_max_ms": all_lat[-1] if all_lat else None,
        "fanout_p50_ms": percentile(fanouts, 50),
        "fanout_p95_ms": percentile(fanouts, 95),
        "fanout_max_ms": fanouts[-1] if fanouts else None,
        "fanout_mean_ms": round(sum(fanouts) / len(fanouts), 2) if fanouts else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mode", choices=["compose", "sandbox-relay"],
                        default="compose")
    parser.add_argument("--control-plane-url", default=DEFAULT_CP_URL)
    parser.add_argument("--gateway-url", default=DEFAULT_GW_URL)
    parser.add_argument("--flag-key", default="fanout-flag")
    parser.add_argument("--subscribers", default="25",
                        help="comma-separated subscriber counts, e.g. 10,25,50")
    parser.add_argument("--samples", type=int, default=10)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--wait-secs", type=float, default=120)
    parser.add_argument("--out", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "results"))
    args = parser.parse_args()

    cp_url = args.control_plane_url.rstrip("/")
    gw_url = args.gateway_url.rstrip("/")
    if not wait_for_service("control plane", f"{cp_url}/api/config/snapshot", args.wait_secs):
        return 2
    if not wait_for_service("gateway", f"{gw_url}/api/config", args.wait_secs):
        return 2

    relay = None
    if args.mode == "sandbox-relay":
        relay = ControlPlaneEventRelay(cp_url, gw_url)
        relay.start()
        ensure_flag(cp_url, args.flag_key)
        # Primer: the control plane's /internal/config-events feed only
        # flushes HTTP headers when the first event is sent, so generate
        # one event before waiting for the relay to come up (see
        # propagation_bench.py for the same note).
        http_json("PATCH", f"{cp_url}/api/flags/{args.flag_key}/rollout",
                  {"percentage": 10.0, "actor": "fanout-primer"}, timeout=10)
        if not relay.ready.wait(timeout=30):
            print("ERROR: control plane event feed did not open", file=sys.stderr)
            return 2

    counts = [int(x) for x in args.subscribers.split(",")]
    print(f"SSE fan-out benchmark [{args.mode}]: {args.samples} samples each, "
          f"subscribers={counts}, flag={args.flag_key}")
    all_series = []
    try:
        for n in counts:
            samples = run_fanout(args, n, relay)
            stats = summarize(samples)
            stats["mode"] = args.mode
            all_series.append(stats)
            print(f"  [{n} subs] fan-out p50 {stats['fanout_p50_ms']} ms, "
                  f"p95 {stats['fanout_p95_ms']} ms, max {stats['fanout_max_ms']} ms, "
                  f"misses {stats['total_misses']}")
    except RuntimeError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    os.makedirs(args.out, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    notes = {
        "compose": "Real stack: control plane -> Kafka topic flag-config-events "
                   "-> gateway Kafka consumer -> SSE to N subscribers.",
        "sandbox-relay": "Sandbox profile (H2 + in-process bus, no Kafka/Docker). "
                         "The benchmark relayed each event from the control "
                         "plane's /internal/config-events SSE feed to the "
                         "gateway's /internal/events ingress because Java "
                         "processes cannot open outbound TCP in the authoring "
                         "sandbox. Measured latency INCLUDES the relay hop; "
                         "it is NOT a Kafka fan-out number.",
    }[args.mode]
    doc = {
        "benchmark": "SSE fan-out (one flag update -> N concurrent subscribers)",
        "mode": args.mode,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "control_plane_url": cp_url,
        "gateway_url": gw_url,
        "flag_key": args.flag_key,
        "samples_per_count": args.samples,
        "warmup_samples": args.warmup,
        "per_sample_timeout_s": args.timeout,
        "relay": ({"relayed_events": relay.relayed, "failed_relays": relay.failed}
                  if relay is not None else None),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
        },
        "notes": notes,
        "series": all_series,
    }
    json_path = os.path.join(args.out, f"fanout-{args.mode}-{stamp}.json")
    with open(json_path, "w") as f:
        json.dump(doc, f, indent=2)
    lines = [f"# SSE fan-out — {args.mode}", "",
             f"Generated {doc['generated_at_utc']} (UTC). "
             f"{args.samples} samples per subscriber count.",
             "", "| Subscribers | Fan-out p50 | Fan-out p95 | Fan-out max | Per-sub p95 | Misses |",
             "|---|---|---|---|---|---|"]
    for s in all_series:
        lines.append(f"| {s['subscribers']} | {s['fanout_p50_ms']} ms | "
                     f"{s['fanout_p95_ms']} ms | {s['fanout_max_ms']} ms | "
                     f"{s['per_subscriber_p95_ms']} ms | {s['total_misses']} |")
    lines += ["", f"Notes: {notes}", "",
              f"Full data: `{os.path.basename(json_path)}`", ""]
    md_path = os.path.join(args.out, f"fanout-{args.mode}-{stamp}.md")
    with open(md_path, "w") as f:
        f.write("\n".join(lines))
    print(f"results: {json_path}\n         {md_path}")
    return 0 if all(s["total_misses"] == 0 for s in all_series) else 1


if __name__ == "__main__":
    raise SystemExit(main())
