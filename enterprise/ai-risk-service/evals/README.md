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
# export LLM_MODEL="meta/llama-3.1-8b-instruct"
cd enterprise/ai-risk-service
uvicorn app:app --port 8090
curl -X POST localhost:8090/flags/checkout-redesign/explain \
  -H 'Content-Type: application/json' \
  -d '{"metrics": {"sample_size": 5000, "error_rate": 0.09, "baseline_error_rate": 0.01, "latency_p95_ms": 210, "baseline_latency_p95_ms": 200, "success_rate": 0.99, "baseline_success_rate": 0.99, "current_rollout_percentage": 10}}'
# -> {"source": "llm", "provider": "nvidia-nim", "model": "meta/llama-3.1-8b-instruct", ...}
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

## What a live NIM run is still pending

As of the latest commit there is **no live NIM run recorded**: the
authoring sandbox has no `NVIDIA_API_KEY` / `NGC_API_KEY`, and the key
is the user's to provide. Run
`NVIDIA_API_KEY=... python3 evals/run_evals.py --live` and commit the
`evals/results/evals-live-nim-*.json/.md` files it produces.
