# SSE fan-out — sandbox-relay

Generated 2026-12-02T20:40:56.938895+00:00 (UTC). 10 samples per subscriber count.

| Subscribers | Fan-out p50 | Fan-out p95 | Fan-out max | Per-sub p95 | Misses |
|---|---|---|---|---|---|
| 10 | 63.05 ms | 99.88 ms | 99.88 ms | 96.99 ms | 0 |
| 25 | 89.0 ms | 157.73 ms | 157.73 ms | 95.18 ms | 0 |
| 50 | 79.47 ms | 101.7 ms | 101.7 ms | 97.55 ms | 0 |

Notes: Sandbox profile (H2 + in-process bus, no Kafka/Docker). The benchmark relayed each event from the control plane's /internal/config-events SSE feed to the gateway's /internal/events ingress because Java processes cannot open outbound TCP in the authoring sandbox. Measured latency INCLUDES the relay hop; it is NOT a Kafka fan-out number.

Full data: `fanout-sandbox-relay-20261202-204056.json`
