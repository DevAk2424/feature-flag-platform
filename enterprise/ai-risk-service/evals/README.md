# Explainer evals + NVIDIA NIM

The release *decision* is the deterministic rules engine in
`risk_engine.py`. The explainer (`explainer.py`) only narrates it. These
evals prove the narration stays honest: an LLM explanation must use only
the recommendation's own numbers, and any LLM failure must fall back to
the deterministic template with the reason recorded.

## NVIDIA NIM (first-class preset)

The explainer speaks the OpenAI-compatible `/chat/completions` API, and
NVIDIA NIM exposes exactly that API at `https://integrate.api.nvidia.com/v1`.
No new code path, no new dependency — just configuration:

```bash
# Get a key at https://build.nvidia.com (free tier) — never commit it.
export NVIDIA_API_KEY="nvapi-..."          # or NGC_API_KEY
export LLM_PROVIDER=nvidia-nim             # switches key lookup + defaults
# Optional overrides (defaults shown):
# export LLM_BASE_URL="https://integrate.api.nvidia.com/v1"
# export LLM_MODEL="nvidia/nemotron-3.5-lightning-30b-a3b"
cd enterprise/ai-risk-service
uvicorn app:app --port 8090
curl -X POST localhost:8090/flags/checkout-redesign/explain \
  -H 'Content-Type: application/json' \
  -d '{"metrics": {"sample_size": 5000, "error_rate": 0.09, "baseline_error_rate": 0.01, "latency_p95_ms": 210, "baseline_latency_p95_ms": 200, "success_rate": 0.99, "baseline_success_rate": 0.99, "current_rollout_percentage": 10}}'
# -> {"source": "llm", "provider": "nvidia-nim", "model": "nvidia/nemotron-3.5-lightning-30b-a3b", ...}
```

`LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` still override the NIM
defaults when set. With no key at all the explainer renders the template
(`source: "template"`, `fallback_reason: "llm-not-configured"`).

## Running the evals

```bash
cd enterprise/ai-risk-service
python3 evals/run_evals.py            # mock mode: offline, no key needed
python3 evals/run_evals.py --live     # live NIM mode: needs NVIDIA_API_KEY
```

Mock mode runs 8 cases against scripted mock LLM responses:

| Case | What it proves |
|---|---|
| `rollback-spike-grounded` | LLM text using only the recommendation's numbers passes the checker |
| `continue-healthy-grounded` | Same for a CONTINUE recommendation |
| `hold-low-sample-grounded` | Same for a HOLD (low sample) |
| `hold-moderate-grounded` | Same for a HOLD (moderate regression) |
| `hallucinated-numbers-flagged` | Mock invents 99.9% / 500 ms — the checker must flag it (eval passes when flagged) |
| `empty-llm-output-falls-back` | Whitespace-only LLM output -> template, `llm-empty-response` |
| `llm-error-falls-back` | LLM exception -> template, `llm-error: RuntimeError` |
| `no-key-renders-template` | No key -> template, `llm-not-configured` |

`--live` re-runs the four grounded cases against the real NIM endpoint
and checks them with the same groundedness checker. Without a key it
prints a skip notice and exits 0 with mock results only. **Mock results
are never presented as a live NIM run** — reports carry
`"mode": "mock"` or `"mode": "live-nim"`.

## Live NIM run — recorded 2026-12-02

A live run against `https://integrate.api.nvidia.com/v1` with model
`nvidia/nemotron-3.5-lightning-30b-a3b` passed **4/4 grounded cases**
(all `source: llm`, no violations). Results:
`evals/results/evals-live-nim-20261202-235931.json` (+ `.md`).

Two findings from that run, both fixed in this commit:

- The explainer's `max_tokens` was 1500, and the model spent all 1500
  tokens on reasoning before producing any content, so 2 of the first
  6 live calls fell back to the template (`llm-empty-response`,
  `finish_reason: length`, 1500 reasoning tokens, no content). The
  ceiling is now 4096: the rollback prompt measured 1902 reasoning
  tokens before its answer.
- The checker flagged a correct answer: the model wrote "65%
  confidence" for the prompt's confidence 0.65, and the checker treated
  65 as invented. The checker now accepts a percent written as its
  matching fraction (65% == 0.65), with tests in `tests/test_evals.py`.

`--live` runs only the four grounded cases. The other four are
`mock_only`: they test scripted behaviour (a planted hallucination,
an empty response, an injected error, no key) that a real model
answering honestly can never reproduce.
