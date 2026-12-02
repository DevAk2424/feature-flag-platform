#!/usr/bin/env python3
"""Relay helper for the demo capture.

In the sandbox profile the gateway cannot subscribe to the control
plane itself (Java processes cannot open outbound TCP here), so this
relays flag-config events from the control plane's
/internal/config-events SSE feed to the gateway's /internal/events
ingress — the same applyEvent path the Kafka consumer uses in
production. Run it in the background while capturing the demo; kill it
afterwards. (Same mechanism as the sandbox-relay benchmark mode.)
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "..", "enterprise", "infra", "benchmark"))
from propagation_bench import ControlPlaneEventRelay  # noqa: E402

if __name__ == "__main__":
    cp = os.environ.get("CONTROL_PLANE_URL", "http://localhost:8080")
    gw = os.environ.get("GATEWAY_URL", "http://localhost:8081")
    relay = ControlPlaneEventRelay(cp, gw)
    relay.start()
    # Primer first: the CP feed only flushes HTTP headers when the first
    # event is sent, so generate one event so the relay can come up
    # (see benchmark README, "The relay primer").
    import json, urllib.request
    # Primer: the CP feed only flushes HTTP headers when the first event
    # is sent, so generate one event so the relay can come up (see
    # benchmark README, "The relay primer"). Retry until the control
    # plane answers — the relay is usually started right after the
    # services launch, before the CP has finished booting.
    primed = False
    for _ in range(45):
        try:
            req = urllib.request.Request(
                cp + "/api/flags/checkout-redesign/rollout",
                data=json.dumps({"percentage": 10.0, "actor": "demo-relay-primer"}).encode(),
                method="PATCH", headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=5)
            primed = True
            break
        except Exception:
            time.sleep(2)
    if not primed:
        print("ERROR: control plane never answered the primer PATCH", flush=True)
        sys.exit(1)
    if not relay.ready.wait(timeout=30):
        print("ERROR: relay did not come up", flush=True)
        sys.exit(1)
    print(f"relay up: cp={cp} gw={gw} (relayed={relay.relayed})", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
