# Distributed Feature Flag and Release Control Platform

[![CI](https://github.com/DevAk2424/feature-flag-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/DevAk2424/feature-flag-platform/actions/workflows/ci.yml)

A LaunchDarkly-style feature-flag platform built by **Akshay K**: flag
configuration is distributed to application instances, evaluated locally at
low latency, rolled out gradually, kill-switched instantly, and guarded by
an **AI release-risk agent** that recommends rollout / hold / rollback — but
can only act through a human-approved, audit-logged proposal.

This repo contains two generations:

- **v1 (`v1/`)** — Python 3.12 stdlib-only reference implementation
  (REST control plane, polling SDK, dashboard). Still runnable, 32 tests.
  Marked `linguist-vendored` in `.gitattributes`, so the language bar
  reflects the v2 Enterprise stack (Java) rather than the legacy code.
- **v2 Enterprise (`enterprise/`)** — microservices: Java 21 / Spring Boot
  control plane + streaming gateway, Python FastAPI AI service, React
  dashboard, **streaming-first** config propagation (Kafka topics + SSE
  instead of REST polling). See `TEST_RESULTS.md` for sandbox test evidence.

## Demo

![Demo: the React dashboard driving the live stack — SSE snapshot, rollout to 50%, AI proposal CONTINUE_ROLLOUT to 75%, approval applied live](docs/demo.gif)

Real screenshots, not a mockup: the React dashboard against the live
sandbox stack (control plane :8080, gateway :8081, AI service :8090) —
the dashboard loads from the live SSE stream, a rollout change to 50%
propagates live, the AI risk agent proposes CONTINUE_ROLLOUT to 75%,
and approval moves the flag to 75%, audit-logged. Captured 2026-12-02
with `docs/demo/run_demo.sh` (Playwright + headless Chromium). One
sandbox quirk, stated plainly: the page is loaded from a `file://` copy
of the built frontend because this sandbox's Chromium forces Local
Network Access checks on for navigations and `http://localhost` never
loads — the data is live either way; only the page origin differs.

**At a glance:** Java 21 / Spring Boot (control plane + streaming
gateway) · Python / FastAPI (AI risk service; LLM explainer via NVIDIA
NIM or any OpenAI-compatible API) · React 18 (dashboard) · Kafka +
Postgres in prod, H2 + in-process bus in the sandbox profile.
Benchmarks: [Measured numbers](#measured-numbers-sandbox-profile-2026-12-02)
· explainer evals: `enterprise/ai-risk-service/evals/` · CI:
`.github/workflows/ci.yml` · Kubernetes: `enterprise/infra/k8s/`.

## Enterprise v2 architecture

```mermaid
flowchart LR
    UI[React dashboard] -->|commands: rollout / kill switch| CP
    UI -->|SSE: snapshot + deltas + heartbeat| GW
    UI -->|recommendations / proposals| AI
    CP[control-plane-service<br/>Java / Spring Boot + JPA] -->|flag-config-events| K[(Kafka)]
    K --> GW[streaming-gateway-service<br/>Java / Spring Boot WebFlux]
    GW -->|SSE stream| SDK[Application SDKs / clients]
    MET[App metrics] -->|flag-metrics| AI[ai-risk-service<br/>Python / FastAPI]
    AI -->|flag-commands<br/>ONLY after human approval| K
    K --> CP
    CP --- DB[(Postgres<br/>H2 in sandbox)]
    GW -.->|control plane down| LKG[Last-known-good<br/>snapshot, stale=true]
```

| Service | Stack | Responsibility |
|---|---|---|
| `enterprise/flag-common` | Java 21 library | Domain model, SHA-256 stable bucketing, evaluation engine |
| `enterprise/control-plane-service` | Java, Spring Boot MVC + Spring Data JPA | Flag CRUD, monotonic versioning, history, audit, rollback; publishes config events |
| `enterprise/streaming-gateway-service` | Java, Spring Boot WebFlux | Consumes config events; SSE streaming to clients; last-known-good HA |
| `enterprise/ai-risk-service` | Python, FastAPI | Deterministic guardrail recommendations, guarded proposals -> command events, plus an LLM-based explainer (OpenAI-compatible API) with a deterministic template fallback |
| `enterprise/frontend` | React 18 + Vite | Live dashboard on the SSE stream, command controls, risk panel, audit view |
| `enterprise/infra` | Compose / K8s / Prometheus | Postgres, Kafka, Redis, service manifests, scrape config |

## Measured numbers (sandbox profile, 2026-12-02)

All numbers below are from real runs in the authoring sandbox (H2 +
in-process bus + relay hop — **not** Kafka/production latency). Full
per-sample data lives in `enterprise/infra/benchmark/results/`.

| What | Setup | Result |
|---|---|---|
| Flag propagation, CP PATCH → gateway SSE delta | 30 samples, sandbox-relay | p50 20.5 ms, p95 75.2 ms, 0 misses |
| Risk-service evaluation (`POST /analyze`) | 100 samples, template path | p50 2.04 ms, p95 2.57 ms, p99 2.89 ms |
| Risk-service evaluation (`POST /explain`) | 100 samples, template path | p50 1.90 ms, p95 2.20 ms, p99 2.31 ms |
| SSE fan-out, 10 subscribers | 10 samples | fan-out p50 63.1 ms, p95 99.9 ms, 0 misses |
| SSE fan-out, 25 subscribers | 10 samples | fan-out p50 89.0 ms, p95 157.7 ms, 0 misses |
| SSE fan-out, 50 subscribers | 10 samples | fan-out p50 79.5 ms, p95 101.7 ms, 0 misses |

Fan-out barely grows from 10 to 50 subscribers — the gateway's per-client
SSE fan-out is cheap; most of the latency is the propagation path itself.
The Compose/Kafka modes of these benchmarks are wired up but have no
measured numbers yet (no Docker in the authoring sandbox). The explainer
evals are in `enterprise/ai-risk-service/evals/` — 8/8 mock cases pass;
a live NVIDIA NIM run is pending the user's API key.

## What is verified where

- **Live in this sandbox:** all four services + dashboard end to end
  (the GIF above), unit/API suites, benchmarks and mock evals — see
  `TEST_RESULTS.md` for the per-run evidence.
- **Validated statically:** K8s manifests (kubeconform 12/12 against
  Kubernetes 1.31.0 schemas), CI workflow YAML.
- **Not run here:** real Kafka/Postgres, the Docker Compose stack, a
  live single-node K8s cluster (k3s cannot start in this sandbox — the
  cell delegates no cgroup controllers), a green CI run (needs a GitHub
  push), a live NVIDIA NIM call (needs the user's API key).
- **LLM vs rules:** the release *decision* is a deterministic rules
  engine — reproducible and auditable. The LLM only narrates that
  decision in plain language. Every explanation carries
  `source: "llm" | "template"`, so template output is never presented
  as LLM output.

## Quick start

### Enterprise v2 with Docker Compose (production-shaped)

```bash
cd enterprise/infra
docker compose up --build
# Dashboard http://localhost:5173 · Control plane http://localhost:8080
# Gateway SSE http://localhost:8081/stream/config · AI service http://localhost:8090/health
```

### Enterprise v2 sandbox profile (no Docker/Kafka needed)

```bash
export JAVA_HOME=~/workspace/tools/jdk21   # or your own JDK 21
mvn -f enterprise/pom.xml test            # Java suites (offline after first dependency fetch)
cd enterprise/control-plane-service && mvn spring-boot:run   # :8080 (H2, in-process event bus + internal SSE feed)
cd enterprise/streaming-gateway-service && mvn spring-boot:run  # :8081 (subscribes to the feed, re-streams SSE)
cd enterprise/ai-risk-service && uvicorn app:app --port 8090    # Python AI service
cd enterprise/frontend && npm install && npm run dev            # React dashboard :5173
```

### v1 reference implementation

```bash
cd v1
python3 -m featureflags.server --port 8080   # v1 control plane + dashboard
python3 demo.py                              # scripted end-to-end story
python3 -m unittest discover -s tests        # 32 tests
```

**Demo API key (v1 only)**: `demo-api-key-12345` as the `x-api-key` header —
a documented demo credential, not a real secret.

## Design highlights

- **Low-latency evaluation**: pure function of (flag, user); SDKs evaluate
  locally, no network on the hot path (v1 SDK; v2 clients consume the stream).
- **Streaming propagation**: every mutation becomes a `flag-config-events`
  event (Kafka in prod; in-process bus + internal SSE feed in sandbox). The
  gateway streams snapshot -> deltas -> heartbeats over SSE. No polling.
- **Stable hashing**: SHA-256(`flagKey.salt.userKey`) -> bucket 0..9999;
  inclusion is `bucket < pct x 100`, so raising a rollout never drops a user.
- **Versioning & audit**: versions only move forward; rollback restores an
  old snapshot *as a new version*; every change (human or approved AI
  proposal) is audit-logged with actor and old/new values.
- **Guarded AI execution**: the risk agent creates proposals with one-time
  approval tokens. Approval emits a `flag-commands` event; the agent never
  writes flag state directly. Increases are capped at +25% per approval.
- **LLM-based release explainer** (`enterprise/ai-risk-service/explainer.py`):
  the release *decision* is a deterministic rules engine — reproducible and
  auditable. The explainer only narrates that decision in plain language via
  `POST /flags/{key}/explain`. With an OpenAI-compatible API configured
  (`LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL`, see
  `enterprise/infra/.env.example`), the prose is LLM-generated from a prompt
  built only from the recommendation's own numbers; without a key, or if the
  call fails, a deterministic template renders the same facts instead. Every
  response carries `source: "llm" | "template"`, so template output is never
  presented as LLM output. No new dependencies — the client is stdlib-only,
  and the service still runs and tests fully offline.

See `docs/system-design.md` for the deep dive and `TEST_RESULTS.md` for
measured test evidence.
