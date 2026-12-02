# Benchmark runner: stdlib-only Python, no extra dependencies.
FROM python:3.12-slim
WORKDIR /bench
COPY propagation_bench.py ./
ENTRYPOINT ["python3", "propagation_bench.py"]
# Defaults target the Compose service names; override at run time.
CMD ["--mode", "compose",
     "--control-plane-url", "http://control-plane:8080",
     "--gateway-url", "http://streaming-gateway:8081",
     "--samples", "30", "--out", "/results"]
