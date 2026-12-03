"""Eval cases for the release explainer.

Each case drives the explainer with a fixed recommendation (from the
deterministic rules engine) and a scripted mock LLM response, then checks
the outcome. No network, no API key — the mock stands in for the LLM.

``expect`` meanings:
- ``"pass"`` — the LLM text is used (source "llm") and the groundedness
  checker finds no violations.
- ``"flagged"`` — the checker must catch invented numbers in the mock
  text. The eval *passes* when the checker flags it: the point is to
  prove the checker works, not that the model is honest.
- ``"fallback"`` — the explainer must fall back to the template with the
  stated ``fallback_reason`` (empty LLM output, LLM error, or no key).

``mock_only`` cases test a scripted behaviour (the checker flagging a
planted hallucination, the empty-output fallback) that a real model
answering honestly can never reproduce. Live runs skip them.
"""
from __future__ import annotations

HEALTHY = {"sample_size": 5000, "error_rate": 0.011, "baseline_error_rate": 0.010,
           "latency_p95_ms": 210, "baseline_latency_p95_ms": 200,
           "success_rate": 0.99, "baseline_success_rate": 0.99,
           "current_rollout_percentage": 10}
SPIKE = dict(HEALTHY, error_rate=0.09)
LOW = dict(HEALTHY, sample_size=42)
MODERATE = dict(HEALTHY, error_rate=0.016, latency_p95_ms=280)

CASES = [
    {
        "name": "rollback-spike-grounded",
        "flag_key": "checkout-redesign",
        "metrics": SPIKE,
        "mock_text": (
            "Roll back checkout-redesign: error rate is up 8.0% vs baseline "
            "on a sample of 5000, so the recommendation is ROLLBACK with "
            "confidence 0.90 and a suggested rollout of 0%."
        ),
        "expect": "pass",
    },
    {
        "name": "continue-healthy-grounded",
        "flag_key": "checkout-redesign",
        "metrics": HEALTHY,
        "mock_text": (
            "Continue the rollout of checkout-redesign to 35%: all guardrail "
            "metrics are within tolerance on a sample of 5000, confidence 0.85."
        ),
        "expect": "pass",
    },
    {
        "name": "hold-low-sample-grounded",
        "flag_key": "checkout-redesign",
        "metrics": LOW,
        "mock_text": (
            "Hold checkout-redesign: sample size is only 42, below the "
            "minimum 100, so the recommendation is HOLD with confidence 0.40."
        ),
        "expect": "pass",
    },
    {
        "name": "hold-moderate-grounded",
        "flag_key": "checkout-redesign",
        "metrics": MODERATE,
        "mock_text": (
            "Hold checkout-redesign: error rate is up 0.60% vs baseline and "
            "latency p95 is up 80ms, so the recommendation is HOLD with "
            "confidence 0.65."
        ),
        "expect": "pass",
    },
    {
        "name": "hallucinated-numbers-flagged",
        "flag_key": "checkout-redesign",
        "metrics": SPIKE,
        "mock_text": (
            "Roll back now — error rate jumped 99.9% and latency p95 is up "
            "500 ms, with only 12 users affected."
        ),
        "expect": "flagged",
        "mock_only": True,
    },
    {
        "name": "empty-llm-output-falls-back",
        "flag_key": "checkout-redesign",
        "metrics": HEALTHY,
        "mock_text": "   ",
        "expect": "fallback",
        "fallback_reason": "llm-empty-response",
        "mock_only": True,
    },
    {
        "name": "llm-error-falls-back",
        "flag_key": "checkout-redesign",
        "metrics": SPIKE,
        "mock_error": "RuntimeError",
        "expect": "fallback",
        "fallback_reason": "llm-error: RuntimeError",
    },
    {
        "name": "no-key-renders-template",
        "flag_key": "checkout-redesign",
        "metrics": SPIKE,
        "no_key": True,
        "expect": "fallback",
        "fallback_reason": "llm-not-configured",
    },
]
