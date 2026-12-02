# Flag propagation latency — sandbox-relay

Generated 2026-12-02T20:15:56.716985+00:00 (UTC). Flag `bench-flag`, 30 samples, 10.0s per-sample timeout.

| Metric | Value |
|---|---|
| attempted | 30 |
| observed | 30 |
| misses | 0 |
| min | 13.67 ms |
| mean | 37.48 ms |
| p50 | 20.5 ms |
| p95 | 75.18 ms |
| p99 | 84.21 ms |
| max | 84.21 ms |

Notes: Sandbox profile (H2 + in-process bus, no Kafka/Docker). The benchmark relayed each event from the control plane's /internal/config-events SSE feed to the gateway's /internal/events ingress because Java processes cannot open outbound TCP in the authoring sandbox. Measured latency INCLUDES the relay hop; it is NOT a Kafka propagation number.

Full per-sample data: `propagation-sandbox-relay-20261202-201556.json`
