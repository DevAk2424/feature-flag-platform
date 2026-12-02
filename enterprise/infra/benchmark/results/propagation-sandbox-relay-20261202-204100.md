# Flag propagation latency — sandbox-relay

Generated 2026-12-02T20:41:00.722343+00:00 (UTC). Flag `bench-flag`, 10 samples, 10.0s per-sample timeout.

| Metric | Value |
|---|---|
| attempted | 10 |
| observed | 10 |
| misses | 0 |
| min | 14.45 ms |
| mean | 39.59 ms |
| p50 | 26.33 ms |
| p95 | 77.69 ms |
| p99 | 77.69 ms |
| max | 77.69 ms |

Notes: Sandbox profile (H2 + in-process bus, no Kafka/Docker). The benchmark relayed each event from the control plane's /internal/config-events SSE feed to the gateway's /internal/events ingress because Java processes cannot open outbound TCP in the authoring sandbox. Measured latency INCLUDES the relay hop; it is NOT a Kafka propagation number.

Full per-sample data: `propagation-sandbox-relay-20261202-204100.json`
