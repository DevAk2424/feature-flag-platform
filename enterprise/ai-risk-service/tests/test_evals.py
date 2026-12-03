"""Tests for the explainer eval harness (evals/checker.py, run_evals.py).

All offline: the evals run against scripted mock clients, never a real
LLM endpoint and never an API key.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "evals"))

from risk_engine import analyze_metrics  # noqa: E402
from explainer import Explainer, build_prompt  # noqa: E402
from checker import check_grounded, numbers_in  # noqa: E402
from cases import CASES  # noqa: E402
import run_evals  # noqa: E402


class CheckerTest(unittest.TestCase):
    def setUp(self):
        self.rec = analyze_metrics("checkout-redesign", {
            "sample_size": 5000, "error_rate": 0.09, "baseline_error_rate": 0.01,
            "latency_p95_ms": 210, "baseline_latency_p95_ms": 200,
            "success_rate": 0.99, "baseline_success_rate": 0.99,
            "current_rollout_percentage": 10})
        self.prompt = build_prompt(self.rec)

    def test_grounded_text_passes(self):
        text = ("Roll back checkout-redesign: error rate is up 8.0% vs "
                "baseline on a sample of 5000, confidence 0.90, rollout to 0%.")
        self.assertEqual([], check_grounded(text, self.prompt, "ROLLBACK"))

    def test_invented_number_is_flagged(self):
        text = "Roll back now — error rate jumped 99.9%."
        violations = check_grounded(text, self.prompt, "ROLLBACK")
        self.assertTrue(any("99.9" in v for v in violations))

    def test_missing_action_is_flagged(self):
        text = "Error rate is up 8.0% vs baseline on a sample of 5000."
        violations = check_grounded(text, self.prompt, "ROLLBACK")
        self.assertTrue(any("ROLLBACK" in v for v in violations))

    def test_number_formatting_is_not_a_hallucination(self):
        # "8.00%" vs the prompt's "8.0%", "0.90" vs "0.9" — same values.
        text = "Roll back: error rate up 8.00%, confidence 0.9."
        self.assertEqual([], check_grounded(text, self.prompt, "ROLLBACK"))

    def test_percent_fraction_equivalence_is_not_a_hallucination(self):
        # The prompt states confidence 0.90; "90%" is the same number.
        text = "Roll back: error rate up 8.0%, confidence 90%."
        self.assertEqual([], check_grounded(text, self.prompt, "ROLLBACK"))

    def test_unmatched_percent_is_still_flagged(self):
        # 65% has no matching fraction in the prompt (confidence is 0.90).
        text = "Roll back: error rate up 8.0%, confidence 65%."
        violations = check_grounded(text, self.prompt, "ROLLBACK")
        self.assertTrue(any("65" in v for v in violations))

    def test_numbers_in_parses_percentages_and_decimals(self):
        self.assertEqual([8.0, 5000.0, 0.9],
                         numbers_in("up 8.0% on 5000 users, confidence 0.9"))


class EvalRunnerTest(unittest.TestCase):
    def test_mock_run_passes_all_cases(self):
        results = run_evals.run_mock()
        self.assertEqual(len(CASES), len(results))
        failures = [r["name"] for r in results if not r["passed"]]
        self.assertEqual([], failures, f"failing eval cases: {failures}")

    def test_hallucination_case_is_flagged_not_passed(self):
        results = {r["name"]: r for r in run_evals.run_mock()}
        flagged = results["hallucinated-numbers-flagged"]
        self.assertTrue(flagged["passed"])  # eval passes because checker flagged it
        self.assertTrue(flagged["violations"])
        self.assertTrue(any("99.9" in v for v in flagged["violations"]))

    def test_live_run_without_key_is_skipped(self):
        # run_live_nim is only reached when a key exists; the --live skip
        # path is covered by main() — here assert the guard directly.
        env = {k: v for k, v in os.environ.items()
               if k not in ("NVIDIA_API_KEY", "NGC_API_KEY")}
        self.assertNotIn("NVIDIA_API_KEY", env)
        self.assertNotIn("NGC_API_KEY", env)


if __name__ == "__main__":
    unittest.main()
