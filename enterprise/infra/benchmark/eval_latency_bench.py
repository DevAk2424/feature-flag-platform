#!/usr/bin/env python3
"""Risk-service evaluation latency benchmark.

Measures the ai-risk-service's HTTP evaluation path end to end (client
perspective, localhost): POST /flags/{key}/analyze (deterministic rules
engine) and POST /flags/{key}/explain (rules engine + template narration;
no LLM key is configured here, so the explain series measures the
template path, not an LLM call).

Per endpoint: warmup calls, then N timed samples, reporting p50/p95/p99,
mean, min, max. Results are written as timestamped JSON + Markdown in
``results/``.

Usage:
    python3 eval_latency_bench.py --ai-url http://localhost:8090 --samples 100

Standard library only — no dependencies, runs anywhere Python 3.11+ does.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

DEFAULT_AI_URL = "http://localhost:8090"

# A realistic, healthy metrics payload (same shape as the service's tests).
HEALTHY = {"sample_size": 5000, "error_rate": 0.011, "baseline_error_rate": 0.010,
           "latency_p95_ms": 210, "baseline_latency_p95_ms": 200,
           "success_rate": 0.99, "baseline_success_rate": 0.99,
           "current_rollout_percentage": 10}
SPIKE = dict(HEALTHY, error_rate=0.09)


def http_json(method, url, body=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw else None), time.perf_counter() - t0
    except urllib.error.HTTPError as e:
        return e.code, None, time.perf_counter() - t0


def percentile(sorted_values, p):
    if not sorted_values:
        return None
    rank = math.ceil(p / 100 * len(sorted_values))
    return sorted_values[max(0, min(rank, len(sorted_values)) - 1)]


def measure_endpoint(ai_url, path, flag_key, payloads, samples, warmup):
    url = f"{ai_url.rstrip('/')}/flags/{flag_key}{path}"
    for i in range(warmup):
        http_json("POST", url, {"metrics": payloads[i % len(payloads)]})
    latencies = []
    errors = 0
    for i in range(samples):
        status, _, dt = http_json("POST", url, {"metrics": payloads[i % len(payloads)]})
        if status != 200:
            errors += 1
        else:
            latencies.append(round(dt * 1000, 3))
    latencies.sort()
    return {
        "endpoint": path,
        "attempted": samples,
        "errors": errors,
        "observed": len(latencies),
        "min_ms": latencies[0] if latencies else None,
        "mean_ms": round(sum(latencies) / len(latencies), 3) if latencies else None,
        "p50_ms": percentile(latencies, 50),
        "p95_ms": percentile(latencies, 95),
        "p99_ms": percentile(latencies, 99),
        "max_ms": latencies[-1] if latencies else None,
    }


def wait_for_service(ai_url, wait_secs):
    deadline = time.perf_counter() + wait_secs
    while True:
        status, _, _ = http_json("GET", f"{ai_url.rstrip('/')}/health", timeout=5)
        if status == 200:
            return True
        if time.perf_counter() >= deadline:
            return False
        time.sleep(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ai-url", default=DEFAULT_AI_URL)
    parser.add_argument("--flag-key", default="checkout-redesign")
    parser.add_argument("--samples", type=int, default=100)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--wait-secs", type=float, default=60)
    parser.add_argument("--out", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "results"))
    args = parser.parse_args()

    if not wait_for_service(args.ai_url, args.wait_secs):
        print(f"ERROR: ai-risk-service did not become ready at {args.ai_url}",
              file=sys.stderr)
        return 2

    payloads = [HEALTHY, SPIKE]  # alternate so both code paths are timed
    print(f"Eval latency benchmark: {args.samples} samples per endpoint, "
          f"ai={args.ai_url}")
    series = []
    for path in ("/analyze", "/explain"):
        s = measure_endpoint(args.ai_url, path, args.flag_key, payloads,
                             args.samples, args.warmup)
        series.append(s)
        print(f"  {path}: p50 {s['p50_ms']} ms, p95 {s['p95_ms']} ms, "
              f"p99 {s['p99_ms']} ms, mean {s['mean_ms']} ms "
              f"({s['observed']}/{s['attempted']}, errors {s['errors']})")

    os.makedirs(args.out, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    doc = {
        "benchmark": "risk-service evaluation latency (HTTP, localhost)",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "ai_url": args.ai_url,
        "flag_key": args.flag_key,
        "samples_per_endpoint": args.samples,
        "warmup_calls": args.warmup,
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
        },
        "notes": "Template explainer path (no LLM key configured); the "
                 "/explain series includes rules-engine evaluation + "
                 "template narration. Not an LLM-call latency number.",
        "series": series,
    }
    json_path = os.path.join(args.out, f"eval-latency-{stamp}.json")
    with open(json_path, "w") as f:
        json.dump(doc, f, indent=2)
    lines = ["# Risk-service evaluation latency", "",
             f"Generated {doc['generated_at_utc']} (UTC). "
             f"{args.samples} samples per endpoint, warmup {args.warmup}.",
             "", "| Endpoint | p50 | p95 | p99 | mean | max |",
             "|---|---|---|---|---|---|"]
    for s in series:
        lines.append(f"| `{s['endpoint']}` | {s['p50_ms']} ms | {s['p95_ms']} ms | "
                     f"{s['p99_ms']} ms | {s['mean_ms']} ms | {s['max_ms']} ms |")
    lines += ["", f"Notes: {doc['notes']}", "",
              f"Full data: `{os.path.basename(json_path)}`", ""]
    md_path = os.path.join(args.out, f"eval-latency-{stamp}.md")
    with open(md_path, "w") as f:
        f.write("\n".join(lines))
    print(f"results: {json_path}\n         {md_path}")
    return 0 if all(s["errors"] == 0 for s in series) else 1


if __name__ == "__main__":
    raise SystemExit(main())
