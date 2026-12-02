#!/usr/bin/env bash
# Full demo pipeline: start the live sandbox stack, serve the built
# dashboard, relay events to the gateway, capture 4 screenshots with
# Playwright, and assemble docs/demo.gif. Stops everything afterwards.
#
# Prereqs: the prebuilt jars (enterprise/*/target/*.jar), the AI service
# venv, the built frontend (enterprise/frontend/dist), node + playwright
# (npm i playwright in ~/workspace/tools/playwright-demo), and a
# Chromium — on this VM the Hatch build at /opt/meta-chromium/chrome
# (see docs/demo/capture.js). No Docker/Kafka needed.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
export JAVA_HOME="${JAVA_HOME:-$HOME/workspace/tools/jdk21}"
export PATH="$JAVA_HOME/bin:$PATH"
export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}"

cd "$ROOT/enterprise"
java -jar control-plane-service/target/control-plane-service-2.0.0.jar > /tmp/demo-cp.log 2>&1 &
CP_PID=$!
java -jar streaming-gateway-service/target/streaming-gateway-service-2.0.0.jar > /tmp/demo-gw.log 2>&1 &
GW_PID=$!
(cd ai-risk-service && exec .venv/bin/uvicorn app:app --port 8090 > /tmp/demo-ai.log 2>&1) &
AI_PID=$!

cleanup() {
  kill $CP_PID $GW_PID $AI_PID $RELAY_PID 2>/dev/null || true
  sleep 2
  kill -9 $CP_PID $GW_PID $AI_PID $RELAY_PID 2>/dev/null || true
}
trap cleanup EXIT

wait_for() { # url, label
  for _ in $(seq 1 60); do
    if curl -sf -o /dev/null "$1"; then return 0; fi
    sleep 2
  done
  echo "service not ready: $2 ($1)"; exit 1
}

wait_for http://localhost:8080/api/config/snapshot "control plane"
wait_for http://localhost:8081/api/config "gateway"
wait_for http://localhost:8090/health "ai-risk-service"

# Dashboard copy for the browser: capture.js loads the built frontend
# from file:// (see its header comment for why http://localhost is not
# usable with this sandbox's Chromium). Relativize the absolute asset
# paths the vite build emits so the copy works from any directory.
rm -rf /tmp/demo-dist-file
cp -r "$ROOT/enterprise/frontend/dist" /tmp/demo-dist-file
sed -i 's|src="/assets/|src="./assets/|; s|href="/assets/|href="./assets/|' /tmp/demo-dist-file/index.html
test -f /tmp/demo-dist-file/index.html || { echo "dashboard copy failed"; exit 1; }

# Event relay (sandbox profile: the gateway cannot subscribe directly).
# Started only after the services are up; relay.py itself retries its
# primer PATCH until the control plane answers.
python3 "$ROOT/docs/demo/relay.py" > /tmp/demo-relay.log 2>&1 &
RELAY_PID=$!
for _ in $(seq 1 30); do
  grep -q "relay up" /tmp/demo-relay.log && break || sleep 2
done
grep -q "relay up" /tmp/demo-relay.log || { echo "relay did not come up"; cat /tmp/demo-relay.log; exit 1; }

cd ~/workspace/tools/playwright-demo
NODE_PATH="$PWD/node_modules" node "$ROOT/docs/demo/capture.js"
python3 "$ROOT/docs/demo/assemble_gif.py"
echo "Demo GIF: $ROOT/docs/demo.gif"
