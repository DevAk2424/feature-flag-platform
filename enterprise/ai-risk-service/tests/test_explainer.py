"""Tests for the LLM-based release explainer (explainer.py).

The fallback (template) path is fully tested offline with no API key.
The LLM path is tested with mock clients / a fake urlopen — no real
network call and no API key is ever needed to run this file.
"""
import json
import os
import sys
import unittest

os.environ.setdefault("COMMAND_TRANSPORT", "memory")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from risk_engine import analyze_metrics, CONTINUE, HOLD, ROLLBACK
from explainer import (
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    NIM_BASE_URL,
    NIM_DEFAULT_MODEL,
    Explainer,
    OpenAICompatibleClient,
    build_prompt,
    explain_with_template,
)
from metrics_consumer import InProcessMetricsConsumer
from command_publisher import InMemoryCommandPublisher
from service import RiskService

HEALTHY = {"sample_size": 5000, "error_rate": 0.011, "baseline_error_rate": 0.010,
           "latency_p95_ms": 210, "baseline_latency_p95_ms": 200,
           "success_rate": 0.99, "baseline_success_rate": 0.99,
           "current_rollout_percentage": 10}
SPIKE = dict(HEALTHY, error_rate=0.09)
LOW = dict(HEALTHY, sample_size=42)


class FakeClient:
    """Stand-in for OpenAICompatibleClient: records prompts, returns canned text."""

    def __init__(self, text=None, error=None):
        self.text = text
        self.error = error
        self.prompts = []

    def complete(self, prompt):
        self.prompts.append(prompt)
        if self.error is not None:
            raise self.error
        return self.text


class FakeResponse:
    def __init__(self, status, payload):
        self.status = status
        self._payload = payload

    def read(self):
        return json.dumps(self._payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class TemplateExplainerTest(unittest.TestCase):
    def test_template_when_no_key_configured(self):
        explainer = Explainer.from_env({})
        rec = analyze_metrics("checkout-redesign", SPIKE)
        self.assertEqual(ROLLBACK, rec.action)
        out = explainer.explain(rec)
        self.assertEqual("template", out.source)
        self.assertEqual("llm-not-configured", out.fallback_reason)
        self.assertIsNone(out.model)
        self.assertIn("checkout-redesign", out.text)
        self.assertIn("ROLLBACK", out.text)
        self.assertIn("Suggested rollout: 0%", out.text)
        self.assertIn("error-rate delta +8.00%", out.text)

    def test_template_for_continue(self):
        out = explain_with_template(analyze_metrics("f", HEALTHY))
        self.assertIn("CONTINUE_ROLLOUT", out)
        self.assertIn("Suggested rollout: 35%", out)
        self.assertIn("sample size 5000", out)

    def test_template_for_hold_low_sample(self):
        out = explain_with_template(analyze_metrics("f", LOW))
        self.assertIn("HOLD", out)
        self.assertIn("Insufficient data", out)

    def test_template_is_deterministic(self):
        rec = analyze_metrics("f", SPIKE)
        self.assertEqual(explain_with_template(rec), explain_with_template(rec))

    def test_prompt_contains_only_the_recommendations_own_numbers(self):
        rec = analyze_metrics("checkout-redesign", SPIKE)
        prompt = build_prompt(rec)
        self.assertIn("checkout-redesign", prompt)
        self.assertIn("ROLLBACK", prompt)
        self.assertIn("8.0%", prompt)  # the engine's own reason, verbatim
        self.assertIn('"sample_size": 5000', prompt)
        self.assertIn('"error_rate_delta": 0.08', prompt)


class LLMPathTest(unittest.TestCase):
    def test_llm_path_with_mock_client(self):
        client = FakeClient(text="Error rates spiked, so roll back now.")
        explainer = Explainer(client=client, model="test-model")
        out = explainer.explain(analyze_metrics("checkout-redesign", SPIKE))
        self.assertEqual("llm", out.source)
        self.assertEqual("Error rates spiked, so roll back now.", out.text)
        self.assertEqual("test-model", out.model)
        self.assertIsNone(out.fallback_reason)
        self.assertEqual(1, len(client.prompts))
        self.assertIn("checkout-redesign", client.prompts[0])

    def test_llm_error_falls_back_to_template(self):
        explainer = Explainer(client=FakeClient(error=RuntimeError("boom")))
        out = explainer.explain(analyze_metrics("checkout-redesign", SPIKE))
        self.assertEqual("template", out.source)
        self.assertEqual("llm-error: RuntimeError", out.fallback_reason)
        self.assertIn("ROLLBACK", out.text)

    def test_llm_empty_response_falls_back_to_template(self):
        explainer = Explainer(client=FakeClient(text="   "))
        out = explainer.explain(analyze_metrics("f", HEALTHY))
        self.assertEqual("template", out.source)
        self.assertEqual("llm-empty-response", out.fallback_reason)
        self.assertIn("CONTINUE_ROLLOUT", out.text)


class FromEnvTest(unittest.TestCase):
    def test_from_env_reads_key_model_and_base_url(self):
        env = {"LLM_API_KEY": "sk-test", "LLM_BASE_URL": "http://localhost:11434/v1",
               "LLM_MODEL": "llama3", "LLM_EXPLAIN_ENABLED": "1"}
        explainer = Explainer.from_env(env)
        self.assertTrue(explainer.enabled)
        self.assertEqual("llama3", explainer.model)
        self.assertEqual("http://localhost:11434/v1", explainer.client.base_url)
        self.assertEqual("llama3", explainer.client.model)

    def test_from_env_openai_key_alias(self):
        explainer = Explainer.from_env({"OPENAI_API_KEY": "sk-test"})
        self.assertTrue(explainer.enabled)
        self.assertEqual(DEFAULT_BASE_URL, explainer.client.base_url)
        self.assertEqual(DEFAULT_MODEL, explainer.client.model)

    def test_from_env_disabled_flag_forces_template(self):
        env = {"LLM_API_KEY": "sk-test", "LLM_EXPLAIN_ENABLED": "0"}
        explainer = Explainer.from_env(env)
        out = explainer.explain(analyze_metrics("f", HEALTHY))
        self.assertEqual("template", out.source)
        self.assertEqual("llm-disabled", out.fallback_reason)

    def test_from_env_enabled_without_key_falls_back(self):
        explainer = Explainer.from_env({"LLM_EXPLAIN_ENABLED": "1"})
        out = explainer.explain(analyze_metrics("f", HEALTHY))
        self.assertEqual("template", out.source)
        self.assertEqual("llm-not-configured", out.fallback_reason)


class NimFromEnvTest(unittest.TestCase):
    def test_nim_preset_uses_nvidia_key_endpoint_and_model(self):
        explainer = Explainer.from_env(
            {"LLM_PROVIDER": "nvidia-nim", "NVIDIA_API_KEY": "nvapi-test"})
        self.assertTrue(explainer.enabled)
        self.assertEqual("nvidia-nim", explainer.provider)
        self.assertEqual(NIM_BASE_URL, explainer.client.base_url)
        self.assertEqual(NIM_DEFAULT_MODEL, explainer.client.model)
        self.assertEqual(NIM_DEFAULT_MODEL, explainer.model)

    def test_nim_accepts_ngc_key_alias_and_nim_shorthand(self):
        explainer = Explainer.from_env(
            {"LLM_PROVIDER": "nim", "NGC_API_KEY": "nvapi-test"})
        self.assertEqual("nvidia-nim", explainer.provider)
        self.assertEqual(NIM_BASE_URL, explainer.client.base_url)

    def test_nim_explicit_overrides_win(self):
        explainer = Explainer.from_env({
            "LLM_PROVIDER": "nvidia-nim", "NVIDIA_API_KEY": "nvapi-test",
            "LLM_BASE_URL": "https://example.invalid/v1",
            "LLM_MODEL": "meta/llama-3.1-70b-instruct",
        })
        self.assertEqual("https://example.invalid/v1", explainer.client.base_url)
        self.assertEqual("meta/llama-3.1-70b-instruct", explainer.client.model)

    def test_nim_without_key_falls_back_with_provider_recorded(self):
        explainer = Explainer.from_env({"LLM_PROVIDER": "nvidia-nim"})
        self.assertEqual("nvidia-nim", explainer.provider)
        self.assertEqual(NIM_DEFAULT_MODEL, explainer.model)
        out = explainer.explain(analyze_metrics("f", HEALTHY))
        self.assertEqual("template", out.source)
        self.assertEqual("llm-not-configured", out.fallback_reason)

    def test_generic_provider_ignores_nvidia_key(self):
        # Without LLM_PROVIDER=nvidia-nim, an NVIDIA key alone must not
        # enable the LLM path — it is not an OpenAI key.
        explainer = Explainer.from_env({"NVIDIA_API_KEY": "nvapi-test"})
        self.assertIsNone(explainer.client)
        self.assertFalse(explainer.enabled)

    def test_llm_explanation_records_nim_provider(self):
        explainer = Explainer(
            client=FakeClient(text="Roll back: error rate up 8.0%."),
            model=NIM_DEFAULT_MODEL, provider="nvidia-nim")
        out = explainer.explain(analyze_metrics("checkout-redesign", SPIKE))
        self.assertEqual("llm", out.source)
        self.assertEqual("nvidia-nim", out.provider)
        self.assertEqual(NIM_DEFAULT_MODEL, out.model)


class OpenAIClientTest(unittest.TestCase):
    def test_builds_openai_compatible_request(self):
        seen = {}

        def fake_urlopen(req, timeout=None):
            seen["url"] = req.full_url
            seen["headers"] = dict(req.header_items())
            seen["body"] = json.loads(req.data.decode())
            seen["timeout"] = timeout
            return FakeResponse(200, {"choices": [{"message": {"content": "  hello  "}}]})

        client = OpenAICompatibleClient("sk-test", urlopen=fake_urlopen)
        self.assertEqual("hello", client.complete("explain this"))
        self.assertEqual(DEFAULT_BASE_URL + "/chat/completions", seen["url"])
        self.assertEqual("Bearer sk-test", seen["headers"]["Authorization"])
        self.assertEqual("application/json", seen["headers"]["Content-type"])
        self.assertEqual(DEFAULT_MODEL, seen["body"]["model"])
        self.assertEqual("explain this", seen["body"]["messages"][1]["content"])
        self.assertEqual("system", seen["body"]["messages"][0]["role"])

    def test_non_200_raises(self):
        client = OpenAICompatibleClient(
            "sk-test", urlopen=lambda req, timeout=None: FakeResponse(401, {"error": "bad key"}))
        with self.assertRaises(RuntimeError):
            client.complete("x")

    def test_malformed_response_raises(self):
        client = OpenAICompatibleClient(
            "sk-test", urlopen=lambda req, timeout=None: FakeResponse(200, {"choices": []}))
        with self.assertRaises(RuntimeError):
            client.complete("x")

    def test_client_requires_a_key(self):
        with self.assertRaises(ValueError):
            OpenAICompatibleClient("")


class ServiceAndApiTest(unittest.TestCase):
    def test_service_explain_offline_is_template(self):
        svc = RiskService(InProcessMetricsConsumer(), InMemoryCommandPublisher(),
                          explainer=Explainer.from_env({}))
        svc.ingest("checkout-redesign", SPIKE)
        out = svc.explain("checkout-redesign")
        self.assertEqual("template", out.source)
        self.assertIn("ROLLBACK", out.text)

    def test_service_explain_with_mock_llm(self):
        svc = RiskService(InProcessMetricsConsumer(), InMemoryCommandPublisher(),
                          explainer=Explainer(client=FakeClient(text="LLM says roll back.")))
        svc.ingest("checkout-redesign", SPIKE)
        out = svc.explain("checkout-redesign")
        self.assertEqual("llm", out.source)
        self.assertEqual("LLM says roll back.", out.text)

    def test_explain_endpoint_offline_returns_template(self):
        # The app module builds its service from env at import time; the
        # sandbox/test env has no LLM key, so this must be template output.
        for var in ("LLM_API_KEY", "OPENAI_API_KEY"):
            os.environ.pop(var, None)
        from fastapi.testclient import TestClient
        from app import app
        client = TestClient(app)
        r = client.post("/flags/checkout-redesign/explain",
                        json={"metrics": SPIKE})
        self.assertEqual(200, r.status_code, r.text)
        body = r.json()
        self.assertEqual("template", body["source"])
        self.assertIn("ROLLBACK", body["text"])
        self.assertIsNotNone(body["fallback_reason"])


if __name__ == "__main__":
    unittest.main()
