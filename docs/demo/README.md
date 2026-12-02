# Demo GIF — how it is made

`docs/demo.gif` is screenshots of the real React dashboard driving the
live stack — not a mockup. Regenerate it with:

```bash
docs/demo/run_demo.sh
```

## What the pipeline does

1. Starts the real services from the prebuilt jars / venv: control
   plane `:8080`, streaming gateway `:8081`, AI service `:8090`.
2. Starts `relay.py`, which forwards control-plane config events to
   the gateway (the sandbox profile: Java processes cannot open
   outbound TCP, so the gateway's own subscription cannot connect;
   the relay primes the feed with one PATCH because the control
   plane's SSE feed only flushes headers on the first event).
3. `capture.js` (Playwright + headless Chromium) screenshots four
   moments: dashboard loaded from the live SSE stream → rollout
   PATCH to 50% propagates live → AI proposes CONTINUE_ROLLOUT to
   75% → approval moves the flag to 75%, audit-logged.
4. `assemble_gif.py` (PIL) stitches the frames into `docs/demo.gif`
   with captions. Frames are kept in `docs/demo/frames/`.
5. The script stops all services afterwards (verify: ports 8080 /
   8081 / 8090 free).

## Sandbox quirks (why it works this way)

- **The dashboard loads from `file://`, not `http://localhost`.**
  This sandbox's Chromium build forces Local Network Access checks on
  for navigations, so `http://localhost:4173` never loads
  (`ERR_BLOCKED_BY_LOCAL_NETWORK_ACCESS_CHECKS`, and the
  `--disable-features=...` flags do not switch it off); the VM's
  external IP is not connectable from inside the cell either. A
  `file://` page *can* fetch localhost services, so `run_demo.sh`
  copies `enterprise/frontend/dist` to `/tmp/demo-dist-file` with
  relative asset paths and `capture.js` loads that. The data is live
  either way — only the page origin differs.
- **Chromium:** Playwright cannot download a browser here (the CDN is
  blocked by the egress proxy), so `capture.js` uses the VM's Hatch
  Chromium at `/opt/meta-chromium/chrome`, generating the WebGL domain
  policy file it requires at runtime. Override with `CHROME_PATH`.
- **Proxy:** the browser is launched with proxy env vars stripped —
  it only talks to localhost services.
- **CORS:** the AI service needed `CORSMiddleware` for the
  dashboard's POSTs to work in-browser (the Java services already had
  `@CrossOrigin`). The demo run found this; see `TEST_RESULTS.md`.

## Requirements

Prebuilt jars (`enterprise/*/target/*.jar`), the AI service venv,
the built frontend (`enterprise/frontend/dist`), node + playwright
(`npm i playwright` in `~/workspace/tools/playwright-demo` on this
VM), and a Chromium. No Docker/Kafka needed.
