# Flag propagation latency benchmark

Measures end-to-end flag change propagation latency:

```
control-plane PATCH /api/flags/{key}/rollout
    -> flag-config event (Kafka in prod, in-process bus in sandbox)
    -> streaming gateway applies the event
    -> SSE client on /stream/config sees the delta
```

Per sample: time from just before the PATCH until the matching delta
(same `configVersion` **and** rollout percentage) arrives on the gateway
SSE stream. Reports p50/p95/p99, mean, min, max, sample counts and
misses. Results are written as timestamped JSON + Markdown in `results/`.

## Run it

### Real stack (Docker Compose + Kafka) — the production path

```bash
cd enterprise/infra
docker compose up -d --build          # start postgres, kafka, services
docker compose -f docker-compose.yml -f docker-compose.benchmark.yml \
    --profile benchmark run --rm benchmark
# results in enterprise/infra/benchmark/results/
```

### Sandbox profile (no Docker/Kafka) — smoke measurement

```bash
# Terminal 1: control plane (H2, in-process bus)
cd enterprise/control-plane-service && mvn spring-boot:run
# Terminal 2: gateway (subscribes to the CP feed; in the Muse sandbox its
# own subscription cannot connect, which is exactly why relay mode exists)
cd enterprise/streaming-gateway-service && mvn spring-boot:run
# Terminal 3: benchmark with the relay
python3 enterprise/infra/benchmark/propagation_bench.py \
    --mode sandbox-relay --samples 30
```

Or run the already-built jars:

```bash
java -jar enterprise/control-plane-service/target/control-plane-service-2.0.0.jar
java -jar enterprise/streaming-gateway-service/target/streaming-gateway-service-2.0.0.jar
```

Options: `--samples N` (default 30), `--warmup N` (default 2, unrecorded),
`--timeout SECONDS` per sample (default 10), `--flag-key` (default
`bench-flag`), `--out DIR` (default `results/` next to the script).
Exit code is 0 when every sample was observed, 1 when any timed out.

## What each mode measures (read before quoting numbers)

| Mode | Transport between CP and gateway | Measured latency includes |
|---|---|---|
| `compose` | Kafka topic `flag-config-events` | Produce + broker + consume + gateway apply + SSE fan-out — the production path |
| `sandbox-relay` | The benchmark itself relays each event from the CP's `/internal/config-events` SSE feed to the gateway's `/internal/events` ingress | CP persist + publish + relay hop + gateway apply + SSE fan-out. **Not** a Kafka number. The relay exists because Java processes cannot open outbound TCP in the authoring sandbox, so the gateway's own subscription can't connect there. |

The relay posts through the gateway's `/internal/events` endpoint, i.e. the
same `applyEvent` code path the Kafka consumer uses — only the transport
differs. Results files always record their mode and this caveat in `notes`.

## The relay primer (why the benchmark PATCHes once before starting)

The control plane's `/internal/config-events` feed only flushes HTTP
headers when the first event is sent, so a client connecting to a quiet
feed blocks in `urlopen` until an event happens. Both benchmarks
therefore ensure the flag exists and PATCH it once ("primer") before
waiting for the relay to come up. The service now also sends an initial
SSE comment on subscribe (`Controllers.java`, `InternalEventFeed`) so a
freshly built control plane flushes headers immediately; the primer is
kept anyway because the prebuilt jars predate that fix.

## Status

- **Compose/Kafka run: not yet executed.** No Docker exists in the
  authoring sandbox, so the Kafka path has no measured numbers here —
  only the runnable setup. Run it on a machine with Docker and commit the
  `results/propagation-compose-*.json/.md` files it produces.
- **Sandbox-relay run: executed** — see `results/` for the timestamped
  files from the run in this sandbox. Those numbers are the sandbox
  profile (H2 + in-process bus + relay), not production latency.

---

# Risk-service evaluation latency benchmark

`eval_latency_bench.py` — HTTP end-to-end latency of the ai-risk-service
on localhost: `POST /flags/{key}/analyze` (deterministic rules engine)
and `POST /flags/{key}/explain` (rules engine + template narration; no
LLM key is configured, so this is the template path, not an LLM-call
latency). 100 samples per endpoint after 5 warmups, alternating a
healthy and an error-spike payload.

```bash
# ai-risk-service running on :8090 (uvicorn app:app --port 8090)
python3 enterprise/infra/benchmark/eval_latency_bench.py --samples 100
```

Latest measured run (2026-12-02, sandbox, 4 vCPU, template path, 0 errors):

| Endpoint | p50 | p95 | p99 | mean | max |
|---|---|---|---|---|---|
| `/analyze` | 2.04 ms | 2.57 ms | 2.89 ms | 2.10 ms | 3.07 ms |
| `/explain` | 1.90 ms | 2.20 ms | 2.31 ms | 1.95 ms | 3.09 ms |

Full data: `results/eval-latency-20261202-203835.json` (+ `.md`).

---

# SSE fan-out benchmark

`fanout_bench.py` — one flag update fanned out to N concurrent
subscribers on the gateway's `/stream/config` SSE stream. Per subscriber,
latency is measured from just before the PATCH until that subscriber's
stream delivers the matching delta; the headline number is the **fan-out
time**: the slowest subscriber, i.e. how long until *every* subscriber
has the new config.

```bash
# control plane :8080 + gateway :8081 running (jars or mvn spring-boot:run)
python3 enterprise/infra/benchmark/fanout_bench.py \
    --mode sandbox-relay --subscribers 10,25,50 --samples 10
```

Latest measured run (2026-12-02, sandbox-relay mode, 0 misses):

| Subscribers | Fan-out p50 | Fan-out p95 | Fan-out max | Per-subscriber p95 |
|---|---|---|---|---|
| 10 | 63.05 ms | 99.88 ms | 99.88 ms | 96.99 ms |
| 25 | 89.00 ms | 157.73 ms | 157.73 ms | 95.18 ms |
| 50 | 79.47 ms | 101.70 ms | 101.70 ms | 97.55 ms |

Fan-out barely grows from 10 to 50 subscribers — the gateway's per-client
SSE fan-out is cheap; the bulk of the latency is the propagation path
itself (see the propagation numbers above). Full data:
`results/fanout-sandbox-relay-20261202-204056.json` (+ `.md`). The
Compose/Kafka mode has the same `--mode compose` switch but, like the
propagation benchmark, has no measured numbers yet — no Docker here.
