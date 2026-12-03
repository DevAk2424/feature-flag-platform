# Test Results — Enterprise v2 (and v1 legacy)

## 2026-12-02 session — NIM evals, benchmarks, demo GIF, CI, K8s attempt

Weekend-gaps work, local commits only, nothing pushed. Everything below
ran on 2026-12-02 (UTC) in this sandbox unless marked otherwise.

### Results summary — 2026-12-02 (gaps session)

| Suite / check | Command | Run | Passed |
|---|---|---|---|
| Python — ai-risk-service risk engine (pytest) | `.venv/bin/python -m pytest tests/test_risk_service.py -q` | 10 | 10 |
| Python — explainer incl. 6 NIM preset tests (pytest) | `.venv/bin/python -m pytest tests/test_explainer.py -q` | 25 | 25 |
| Python — API incl. CORS regression test (pytest) | `.venv/bin/python -m pytest tests/test_api.py -q` | 3 | 3 |
| Python — eval harness unit tests (pytest) | `.venv/bin/python -m pytest tests/test_evals.py -q` | 10 | 10 |
| **Python — ai-risk-service full suite** | `.venv/bin/python -m pytest tests/ -q` | **48** | **48** |
| Eval harness, mock run (8 cases) | `python3 evals/run_evals.py` | 8 | 8 |
| Eval harness, **live NIM run (4 grounded cases)** | live NIM, model `nvidia/nemotron-3.5-lightning-30b-a3b` | 4 | **4** |
| Eval-latency bench, 100 samples/endpoint | `python3 enterprise/infra/benchmark/eval_latency_bench.py` | 100+100 | see table |
| SSE fan-out bench, 10/25/50 subscribers | `python3 enterprise/infra/benchmark/fanout_bench.py` | 30 | 0 misses |
| Propagation bench re-run, sandbox-relay | `propagation_bench.py --mode sandbox-relay --samples 10` | 10 | 10 observed, 0 misses |
| Demo GIF capture | `docs/demo/run_demo.sh` | 4 frames | success |
| CI workflow YAML | python yaml parse of `.github/workflows/ci.yml` | — | valid |
| K8s manifests, kubeconform v0.7.0 (K8s 1.31.0 schemas) | `kubeconform -kubernetes-version 1.31.0 enterprise/infra/k8s/` | 12 resources | 12 valid, 0 invalid |
| k3s single-node cluster | `./k3s server` (v1.31.2+k3s1) | — | **could not start** (see below) |

### NIM evals (mock — no live NIM run)

The explainer gained a first-class NVIDIA NIM preset
(`LLM_PROVIDER=nvidia-nim` → `NVIDIA_API_KEY`/`NGC_API_KEY`,
endpoint `https://integrate.api.nvidia.com/v1`, model
`nvidia/nemotron-3.5-lightning-30b-a3b`; `LLM_BASE_URL`/`LLM_MODEL`/`LLM_API_KEY`
override). The eval harness (`enterprise/ai-risk-service/evals/`,
`checker.py` + `cases.py` + `run_evals.py`) checks groundedness
(every number in the LLM text must appear in the prompt), that the
action is named, and that empty/whitespace LLM output falls back to
the template with `fallback_reason` set. 8/8 mock cases pass; results:
`evals/results/evals-mock-20261202-203702.json` (+ `.md`).

### NIM evals — LIVE run recorded 2026-12-02

The dead default model (`meta/llama-3.1-8b-instruct`, EOL 2026-08-26,
HTTP 410) was replaced with `nvidia/nemotron-3.5-lightning-30b-a3b`
across the preset, the eval harness and these notes. A live run
against the real NIM endpoint passed **4/4 grounded cases** (all
`source: llm`, no violations); results:
`enterprise/ai-risk-service/evals/results/evals-live-nim-20261202-235931.json`
(+ `.md`). The first live attempt exposed two real bugs, both fixed
before the passing run: (1) `max_tokens` 1500 was too small — the
model spent all 1500 tokens reasoning and returned no content
(`finish_reason: length`); the ceiling is now 4096 (measured 1902
reasoning tokens on the rollback prompt). (2) The checker flagged a
correct "65% confidence" for the prompt's 0.65; it now accepts a
percent written as its matching fraction. The four non-grounded cases
are `mock_only` and are skipped in live mode: they test scripted
behaviour a real model answering honestly cannot reproduce.

### Benchmarks — eval latency and SSE fan-out (2026-12-02 ~20:38–20:41 UTC)

Real processes from the prebuilt jars + live AI service (template
explainer path, 0 errors). Full per-sample data:
`enterprise/infra/benchmark/results/eval-latency-20261202-203835.*`,
`fanout-sandbox-relay-20261202-204056.*`.

| Metric | Value |
|---|---|
| `/analyze` latency (100 samples) | p50 2.04 ms, p95 2.57 ms, p99 2.89 ms, mean 2.10 ms |
| `/explain` latency, template path (100 samples) | p50 1.90 ms, p95 2.20 ms, p99 2.31 ms, mean 1.95 ms |
| SSE fan-out, 10 subscribers | p50 63.05 ms, p95 99.88 ms, 0 misses |
| SSE fan-out, 25 subscribers | p50 89.0 ms, p95 157.73 ms, 0 misses |
| SSE fan-out, 50 subscribers | p50 79.47 ms, p95 101.7 ms, 0 misses |

Fan-out barely grows with subscriber count; most of the latency is the
propagation path itself. Propagation re-run (10 samples):
p50 26.33 ms, p95 77.69 ms, 10/10 observed.
All sandbox-profile numbers (H2 + in-process bus + relay hop), **not**
Kafka latency.

### Demo GIF — real dashboard, live stack (2026-12-02 ~21:01 UTC)

`docs/demo.gif` (4 frames, 960×721, 219 KiB) is screenshots of the
actual React dashboard driving the live sandbox stack (control plane
:8080, gateway :8081, AI service :8090): dashboard loads from the live
SSE stream → rollout PATCH to 50% propagates live → AI risk agent
proposes CONTINUE_ROLLOUT to 75% → approval flows back through the
control plane and the flag moves to 75%, audit-logged. Frames kept at
`docs/demo/frames/`. Regenerate with `docs/demo/run_demo.sh`.
Capture notes (honest): screenshots use Playwright + the VM's Hatch
Chromium; the dashboard is loaded from a `file://` copy of the built
frontend because this sandbox's Chromium forces Local Network Access
checks on for navigations (`http://localhost:4173` never loads,
`ERR_BLOCKED_BY_LOCAL_NETWORK_ACCESS_CHECKS`, and the VM's external IP
`198.19.0.2` is not connectable from inside the cell). The data is
live either way — only the page origin differs. The run also found and
fixed a real bug (see below).

### Bug found by the demo — AI service had no CORS (fixed, tested)

The dashboard's "Create guarded proposal" button failed in the browser
with a CORS preflight error ("Failed to fetch"): the Java services
allow cross-origin calls via Spring `@CrossOrigin`, but the FastAPI AI
service had no CORS middleware, so its POSTs were blocked. Fixed in
`enterprise/ai-risk-service/app.py` (permissive `CORSMiddleware`,
same posture as the Java services, with a comment to restrict
`allow_origins` before public exposure). Regression test
`test_cors_preflight_and_origin` in `tests/test_api.py` asserts the
OPTIONS preflight returns 200 with `access-control-allow-origin: *`
and that a POST with an `Origin` header carries the header. 46/46 AI
tests pass after the fix.

### CI workflow — written and YAML-validated, never run green

`.github/workflows/ci.yml`: Python (AI unit + API + mock evals + v1
legacy), Java (Maven reactor, setup-java 21), frontend (npm ci/test/
build), manifests (kubeconform). The YAML parses and the job graph was
reviewed; **no green CI run exists** — that requires a push to GitHub,
which is not authorized in this session.

### Kubernetes — manifests validated, cluster could NOT start here

Attempted 2026-12-02 ~21:04–21:24 UTC, honestly recorded:
- Podman 4.9.3 installed via apt. Docker Hub's CloudFront blob host
  times out for podman's Go client (TLS handshake timeout), while
  `curl` downloads the same blobs in seconds — so all base images were
  pulled from `mirror.gcr.io` instead.
- No `/dev/fuse` in this container (mknod denied, no fuse module), so
  the default overlay store cannot build; builds used a separate
  `--storage-driver=vfs` store, `--cgroup-manager=cgroupfs`
  (crun otherwise fails opening sd-bus), `--network=host` (netavark
  is broken: "invalid version number"), and the Hatch egress CA bundle
  mounted in (`PIP_CERT` / `NODE_EXTRA_CA_CERTS`) because the proxy
  does TLS interception and containers lack the CA.
- All four app images built (`flag-platform/*:2.0.0`, incl. a
  `npm install` + `npm run build` frontend stage) plus `postgres:16`
  and `apache/kafka:3.7.0`; saved to
  `~/workspace/tools/k3s/images/{app-images,data-images}.tar`.
- Manifests validated: kubeconform v0.7.0 against Kubernetes 1.31.0
  schemas — **12 resources, Valid: 12, Invalid: 0**.
  (`kubectl apply --dry-run=client` fails without a cluster because it
  tries to download OpenAPI schemas — that is why CI uses kubeconform.)
- k3s v1.31.2+k3s1: the server binary runs, writes the kubeconfig, then
  dies with `level=fatal msg="failed to find cpu cgroup (v2)"`
  (twice, including once with `--kubelet-arg=cgroups-per-qos=false
  --kubelet-arg=enforce-node-allocatable= --kubelet-arg=cpu-cfs-quota=false`).
  Cause: this sandbox cell's cgroup namespace delegates **no
  controllers** — `/sys/fs/cgroup/cgroup.controllers` is empty,
  `cpu.max`/`memory.max` do not exist, and enabling controllers is
  denied. The kubelet cannot run without a cpu cgroup. No `/dev/kvm`
  either, so no nested-VM cluster. **No pod was ever scheduled; no
  in-cluster traffic was tested.** The manifests, images and k3s
  binary are ready for a normal environment.

## 2026-12-02 session — LLM explainer + propagation benchmark

Changes in this session (local commits, nothing pushed): an LLM-based
release explainer in `enterprise/ai-risk-service/` (`explainer.py`, 19 new
tests) and a Docker Compose flag-propagation latency benchmark
(`enterprise/infra/benchmark/`). No Java source file was changed in this
session. Every number below is copied from a real run on 2026-12-02 (UTC);
the Java limitation is stated honestly where it applies.

### Results summary — 2026-12-02

| Suite | Command | Run | Passed | Failed |
|---|---|---|---|---|
| Python — ai-risk-service unit tests, incl. 19 new explainer tests (unittest) | `.venv/bin/python -m unittest discover -s tests` | 29 | 29 | 0 |
| Python — ai-risk-service API tests (pytest, FastAPI TestClient) | `.venv/bin/python -m pytest tests/test_api.py -q` | 2 | 2 | 0 |
| Python — v1 legacy suite (unittest, unchanged) | `cd v1 && python3 -m unittest discover -s tests` | 32 | 32 | 0 |
| React — frontend unit tests (Vitest) | `npm test` (in `enterprise/frontend`) | 5 | 5 | 0 |
| React — frontend production build | `npm run build` | — | **success** | — |
| Benchmark — propagation latency, sandbox-relay mode, 30 samples | `python3 enterprise/infra/benchmark/propagation_bench.py --mode sandbox-relay --samples 30` | 30 | **30 observed, 0 misses** | — |

### What the new tests cover

- **Explainer (19 tests)**: template fallback with no API key (source
  `"template"`, `fallback_reason` `"llm-not-configured"`), template text
  for CONTINUE/HOLD/ROLLBACK, template determinism, prompt built only
  from the recommendation's own numbers; LLM path via a mock client
  (source `"llm"`, model recorded); LLM error and empty-response fall
  back to the template with the reason recorded; `from_env` handling of
  `LLM_API_KEY`/`OPENAI_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`,
  `LLM_EXPLAIN_ENABLED`; the OpenAI-compatible client builds the correct
  request (URL, Bearer auth, model, messages) and raises on non-200 and
  malformed responses; service-level and HTTP-level
  (`POST /flags/{key}/explain`) explain calls return template output
  offline. One real bug was caught and fixed by these tests: a
  whitespace-only LLM "answer" used to pass through as `"llm"` output;
  the explainer now strips and falls back on empty text.

  Live-server check (2026-12-02, real uvicorn processes, no mocks in
  the service): with `LLM_BASE_URL` pointed at a local stub
  OpenAI-compatible API, `POST /flags/checkout-redesign/explain`
  returned `source: "llm"`, `model: "stub-model"` and the stub's text;
  with no key configured the same endpoint returned `source:
  "template"`, `fallback_reason: "llm-not-configured"` and the
  deterministic text. Both servers stopped afterwards.

### Benchmark — live sandbox-relay run (2026-12-02 ~20:15 UTC)

Real processes from the prebuilt jars: control-plane (:8080, H2) and
streaming-gateway (:8081). The benchmark PATCHed `bench-flag` 30 times
(alternating 10% / 90%) and measured control-plane change -> gateway SSE
delta latency. Mode is `sandbox-relay`: the benchmark relayed each event
from the control plane's `/internal/config-events` SSE feed to the
gateway's `/internal/events` ingress (36 events relayed, 0 failed),
because Java processes cannot open outbound TCP in this sandbox, so the
gateway's own subscription cannot connect there. Full per-sample data:
`enterprise/infra/benchmark/results/propagation-sandbox-relay-20261202-201556.json`
(+ `.md` summary).

| Metric | Value |
|---|---|
| attempted / observed / misses | 30 / 30 / 0 |
| min / mean | 13.67 ms / 37.48 ms |
| p50 / p95 / p99 / max | 20.5 ms / 75.18 ms / 84.21 ms / 84.21 ms |

These are sandbox-profile numbers (H2 + in-process bus + relay hop),
**not** Kafka propagation latency. After the run the gateway and control
plane agreed exactly (configVersion 36, `bench-flag` 10.0, v33), and both
services were stopped with ports confirmed closed.

### Java suites — NOT re-run in this session (environment limitation)

The Java suites (flag-common 8, control-plane 6, streaming-gateway 3 —
17/17 on 2026-10-22) could **not** be re-run on 2026-12-02: the Maven
local repository (`~/.m2/repository`) that the October run populated was
lost when the sandbox VM was replaced, and Java outbound TCP is blocked
in this sandbox (Maven fails with "Unsupported or unrecognized SSL
message" — the sandbox interceptor answers instead of Maven Central),
so dependencies cannot be re-fetched by Maven. `curl` to Maven Central
works, but Maven cannot use it. No Java file changed in this session, so
the October results stand as the last verification; the Java services
were additionally executed live from the prebuilt jars in the benchmark
run above (real CP + gateway processes, end-to-end propagation
verified). The Compose/Kafka benchmark mode is likewise not run here —
no Docker exists in this sandbox.

---

Generated from suites **actually run in the Muse sandbox** on
**2026-10-22 (UTC)**. Every number below is copied from a real run; known
sandbox limitations are stated where they affected how a suite was run.

## Environment

| Tool | Version |
|---|---|
| JDK | Temurin OpenJDK 21.0.12.1+1 LTS (`java -version`) |
| Maven | Apache Maven 3.9.9 |
| Python | 3.12.3 (FastAPI 0.159.1 in the ai-risk-service venv) |
| Node / npm | v24.20.0 / 10.9.4 |
| OS | Linux sandbox VM (no Docker, no Kafka broker available) |

> **Sandbox network note (important, honest):** this sandbox's permission
> `other_tcp` is set to *Deny*, which blocks **outbound TCP connections
> initiated by Java processes** — even to `127.0.0.1` (the interceptor
> returns a plain-text notice instead of an HTTP response). Consequences:
> (1) Maven dependencies were fetched with `curl` into the local
> `~/.m2/repository` and all Maven runs below use **offline mode**
> (`mvn -o`); the commands are identical to a normal `mvn test` once
> dependencies are cached. (2) Java tests use MockMvc /
> context-bound WebTestClient (no real sockets). (3) In the integration
> smoke, the gateway's own HTTP subscription to the control plane could
> not connect, so the config event was delivered through the gateway's
> internal event-ingress endpoint, which exercises the *same*
> `applyEvent` path as its Kafka consumer. In any normal environment
> (laptop, CI, Docker) none of these workarounds are needed.

## Results summary

| Suite | Command | Run | Passed | Failed |
|---|---|---|---|---|
| Java — flag-common (JUnit 5) | `mvn -o test -pl flag-common` | 8 | 8 | 0 |
| Java — control-plane-service (JUnit 5, SpringBootTest + MockMvc) | `mvn -o test -pl control-plane-service` | 6 | 6 | 0 |
| Java — streaming-gateway-service (JUnit 5, StepVerifier + WebTestClient) | `mvn -o test -pl streaming-gateway-service -am` | 3 | 3 | 0 |
| **Java — full reactor** | `mvn -o test` (in `enterprise/`) | **17** | **17** | **0** |
| Python — ai-risk-service unit tests (unittest) | `.venv/bin/python -m unittest discover -s tests` | 10 | 10 | 0 |
| Python — ai-risk-service API tests (pytest, FastAPI TestClient) | `.venv/bin/python -m pytest tests/test_api.py -q` | 2 | 2 | 0 |
| Python — v1 legacy suite (unittest, unchanged) | `cd v1 && python3 -m unittest discover -s tests` | 32 | 32 | 0 |
| React — frontend unit tests (Vitest) | `npm test` (in `enterprise/frontend`) | 5 | 5 | 0 |
| React — frontend production build | `npm run build` | — | **success** | — |

Full-reactor Maven footer from the final verification run:
`Tests run: 8 / 6 / 3, Failures: 0, Errors: 0 — BUILD SUCCESS`.

Frontend build artifacts: `dist/index.html` 0.42 kB,
JS bundle 150.32 kB (gzip 48.48 kB), CSS 1.81 kB.

## What the tests cover

- **flag-common**: SHA-256 bucket stability/range, monotonic rollout
  inclusion, 0%/100% edges, rollout distribution (~50% within 44–56%),
  kill switch beating targets, target match, rule operators + ordering,
  FLAG_NOT_FOUND.
- **control-plane**: create/version/audit, rollout patching, kill switch
  evaluation, rollback as a new forward version, **streaming event
  publication on mutation**, approved `FlagCommandEvent` application
  (actor `risk-agent-approved-by:<approver>`), snapshot + actuator
  endpoints over MockMvc. Persistence: Spring Data JPA on H2.
- **streaming-gateway**: SSE stream emits **snapshot first, then a live
  delta** when a flag event is applied; `/api/config` serves the
  last-known-good snapshot with `stale=true` after source disconnect;
  SSE content type.
- **ai-risk-service**: healthy -> CONTINUE (capped +25%), error spike ->
  ROLLBACK, low sample -> HOLD, moderate regression -> HOLD; guarded
  execution: proposal alone publishes nothing, wrong token publishes
  nothing (403 over HTTP), approved proposal publishes exactly one
  `flag-commands` event, double approval refused, HOLD not executable,
  reject marks proposal and publishes nothing.
- **v1 legacy**: the original 32 tests, untouched and still passing.
- **frontend utils**: SSE delta application, snapshot merge, kill-switch
  labelling, risk tones, rollout clamping.

## Integration smoke (sandbox profile, real processes)

Started from the built jars/venv on 2026-10-22 ~01:01–01:05 UTC:
control-plane (:8080), streaming-gateway (:8081), ai-risk-service
(:8090, `COMMAND_TRANSPORT=http`), plus the built frontend `dist/`
served statically (:4173). All health checks passed.

Verified end-to-end:
1. Control plane seeded `checkout-redesign` at 10% and `legacy-search`
   kill-switched; snapshot reported `configVersion=3`.
2. `PATCH rollout -> 30%` on the control plane (flag v2, config v4).
3. The config event was applied by the gateway; an open **SSE stream
   received the snapshot event and then the `flag-config` delta
   containing the 30% rollout** (see sandbox network note above for why
   the event was delivered via the gateway's internal ingress endpoint
   instead of its HTTP subscription).
4. AI risk flow: spike metrics -> proposal -> recommendation
   **ROLLBACK (confidence 0.90)** -> approve with the one-time token ->
   command event -> control plane flag went to **0% (v3)**, and the
   audit log contains the `risk-agent-approved-by:akshay` entry.
5. Frontend `dist/` served with HTTP 200 and the correct page title.
6. All services were stopped after the smoke; ports confirmed closed.

## Not run in this sandbox (designed, code written)

Kafka as a live broker, Postgres as the live database, and the Docker
Compose stack — no Docker daemon exists in this sandbox, and the
Compose file was not executed here. (Podman 4.9.3 was installed
2026-12-02 and all six images were built — see the gaps session above
— but the Compose stack itself was not run, and no container could
host a kubelet: see the k3s note above.) The Kafka producer/consumer
code, JPA prod profile (Postgres), Dockerfiles, Compose file and K8s
manifests are in `enterprise/infra/` and the service repos for
execution in a normal environment. K8s manifests are kubeconform-valid
(12/12); a live single-node deploy was attempted and blocked by the
sandbox's missing cgroup controllers, not by the manifests.

As of 2026-12-02 the Java unit suites are also not re-runnable here:
the Maven local repository from the 2026-10-22 run was lost in a sandbox
VM replacement, and Java outbound TCP is blocked, so Maven cannot
re-fetch dependencies (see the 2026-12-02 session note above). No Java
file changed since the 17/17 run, and the Java services were executed
live from the prebuilt jars in the benchmark run instead.
