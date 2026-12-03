#!/usr/bin/env python3
"""Explainer eval runner — mock by default, live NVIDIA NIM on request.

Mock mode (default, offline, no key needed):
    python3 evals/run_evals.py
    Runs every case in evals/cases.py against scripted mock LLM responses
    and checks the explainer output with evals/checker.py. Results are
    written as timestamped JSON + Markdown in evals/results/.

Live NIM mode (needs the user's NVIDIA API key — never stored here):
    NVIDIA_API_KEY=<key> python3 evals/run_evals.py --live
    Re-runs the same cases against the real NIM endpoint
    (https://integrate.api.nvidia.com/v1, nvidia/nemotron-3.5-lightning-30b-a3b by
    default) and labels the report "live-nim". Without a key in the
    environment, --live prints a skip notice and exits 0 with mock
    results only. Mock results are NEVER presented as a live NIM run:
    the report's "mode" field is "mock" or "live-nim", and live cases
    are checked with the same groundedness checker as mock ones.

Exit code: 0 when every case meets its expectation, 1 otherwise.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from risk_engine import analyze_metrics  # noqa: E402
from explainer import Explainer, build_prompt, NIM_BASE_URL, NIM_DEFAULT_MODEL  # noqa: E402
from checker import check_grounded  # noqa: E402
from cases import CASES  # noqa: E402


class MockClient:
    """Scripted stand-in for OpenAICompatibleClient."""

    def __init__(self, text=None, error=None):
        self.text = text
        self.error = error

    def complete(self, prompt):
        if self.error is not None:
            raise self.error
        return self.text


def run_case(case, explainer):
    rec = analyze_metrics(case["flag_key"], case["metrics"])
    out = explainer.explain(rec)
    prompt = build_prompt(rec)
    violations = check_grounded(out.text, prompt, rec.action) if out.source == "llm" else []
    expect = case["expect"]
    if expect == "pass":
        ok = out.source == "llm" and not violations
    elif expect == "flagged":
        ok = out.source == "llm" and bool(violations)
    elif expect == "fallback":
        ok = (out.source == "template"
              and out.fallback_reason == case.get("fallback_reason"))
    else:  # pragma: no cover - guarded by the cases file
        ok = False
    return {
        "name": case["name"],
        "expect": expect,
        "source": out.source,
        "model": out.model,
        "provider": out.provider,
        "fallback_reason": out.fallback_reason,
        "violations": violations,
        "explanation": out.text,
        "passed": ok,
    }


def run_mock():
    results = []
    for case in CASES:
        if case.get("no_key"):
            explainer = Explainer.from_env({})
        elif case.get("mock_error"):
            error_cls = {"RuntimeError": RuntimeError}.get(case["mock_error"], RuntimeError)
            explainer = Explainer(client=MockClient(error=error_cls("boom")))
        else:
            explainer = Explainer(client=MockClient(text=case.get("mock_text")))
        results.append(run_case(case, explainer))
    return results


def run_live_nim(env):
    """Same cases against the real NIM endpoint. Key must be in env."""
    explainer = Explainer.from_env({
        **env,
        "LLM_PROVIDER": "nvidia-nim",
        "LLM_BASE_URL": env.get("LLM_BASE_URL") or NIM_BASE_URL,
        "LLM_MODEL": env.get("LLM_MODEL") or NIM_DEFAULT_MODEL,
    })
    results = []
    for case in CASES:
        if case.get("no_key") or case.get("mock_error") or case.get("mock_only"):
            continue  # mock-only cases: no-key / error injection / scripted text
        results.append(run_case(case, explainer))
    return results


def write_results(out_dir, mode, results, extra):
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    doc = {
        "evals": "release explainer groundedness + fallback",
        "mode": mode,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "passed": sum(1 for r in results if r["passed"]),
        "failed": sum(1 for r in results if not r["passed"]),
        "total": len(results),
        **extra,
        "results": results,
    }
    json_path = os.path.join(out_dir, f"evals-{mode}-{stamp}.json")
    with open(json_path, "w") as f:
        json.dump(doc, f, indent=2)
    lines = [f"# Explainer evals — {mode}", "",
             f"Generated {doc['generated_at_utc']} (UTC). "
             f"{doc['passed']}/{doc['total']} cases met their expectation.",
             "", "| Case | Expect | Source | Result |",
             "|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['name']} | {r['expect']} | {r['source']} | "
                     f"{'PASS' if r['passed'] else 'FAIL'} |")
    if mode == "mock":
        lines += ["",
                  "Mock mode: scripted mock LLM responses, no network, no "
                  "API key. These results prove the explainer + checker "
                  "behave correctly; they are NOT a live NIM run."]
    else:
        lines += ["",
                  f"Live NIM mode: real calls to {extra.get('base_url')} "
                  f"with model {extra.get('model')}."]
    lines += ["", f"Full per-case data: `{os.path.basename(json_path)}`", ""]
    md_path = os.path.join(out_dir, f"evals-{mode}-{stamp}.md")
    with open(md_path, "w") as f:
        f.write("\n".join(lines))
    return json_path, md_path


def main():
    parser = argparse.ArgumentParser(description="Explainer eval runner")
    parser.add_argument("--live", action="store_true",
                        help="run cases against the real NVIDIA NIM endpoint "
                             "(needs NVIDIA_API_KEY or NGC_API_KEY in env)")
    parser.add_argument("--out", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "results"))
    args = parser.parse_args()

    print("Explainer evals [mock]: scripted mock LLM, no network")
    results = run_mock()
    mode, extra = "mock", {}
    if args.live:
        key = os.environ.get("NVIDIA_API_KEY") or os.environ.get("NGC_API_KEY")
        if not key:
            print("Live NIM run skipped: no NVIDIA_API_KEY / NGC_API_KEY in "
                  "the environment. Mock results only — a live run is "
                  "pending the user's NVIDIA API key.")
        else:
            print(f"Explainer evals [live-nim]: {NIM_BASE_URL} "
                  f"({os.environ.get('LLM_MODEL') or NIM_DEFAULT_MODEL})")
            results = run_live_nim(os.environ)
            mode = "live-nim"
            extra = {"base_url": NIM_BASE_URL,
                     "model": os.environ.get("LLM_MODEL") or NIM_DEFAULT_MODEL}
    json_path, md_path = write_results(args.out, mode, results, extra)
    for r in results:
        flag = "PASS" if r["passed"] else "FAIL"
        detail = ""
        if r["violations"]:
            detail = f" — {'; '.join(r['violations'])}"
        print(f"  {flag} {r['name']} (expect {r['expect']}, "
              f"source {r['source']}){detail}")
    print(f"results: {json_path}\n         {md_path}")
    return 0 if all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
