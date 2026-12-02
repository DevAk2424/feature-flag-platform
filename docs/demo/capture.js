// Demo capture: drives the REAL dashboard against the REAL live stack
// (control plane :8080, gateway :8081, AI service :8090) and screenshots
// four moments of the story. The relay (docs/demo/relay.py) must be
// running so gateway SSE deltas flow in the sandbox profile.
//
// The dashboard is loaded from a file:// copy of the built frontend
// (run_demo.sh copies enterprise/frontend/dist to /tmp/demo-dist-file
// with relative asset paths). That is deliberate: this sandbox's
// Chromium build forces Local Network Access checks on for navigations,
// so http://localhost:4173 never loads (ERR_BLOCKED_BY_LOCAL_NETWORK_ACCESS_CHECKS),
// but a file:// page may fetch localhost services — the dashboard's SSE
// stream, rollout PATCHes and AI calls all work from file://, verified
// 2026-12-02. The data is live either way; only the page origin differs.
//
// Usage (from repo root):
//   docs/demo/run_demo.sh            # full pipeline: serve, relay, capture, GIF
// Or manually:
//   cp -r enterprise/frontend/dist /tmp/demo-dist-file   # + relativize /assets/ paths
//   python3 docs/demo/relay.py &
//   node docs/demo/capture.js
//   python3 docs/demo/assemble_gif.py
//
// Requires: playwright + a Chromium browser (see docs/demo/README.md).
// Screenshots land in docs/demo/frames/*.png; the GIF is docs/demo.gif.
const { chromium } = require('playwright');
const fs = require('fs');
const os = require('os');
const crypto = require('crypto');
const path = require('path');

const DASHBOARD = process.env.DEMO_URL || 'file:///tmp/demo-dist-file/index.html';
const CP = process.env.CONTROL_PLANE_URL || 'http://localhost:8080';
const OUT = path.join(__dirname, 'frames');

// This sandbox has no downloadable Chromium (the Playwright CDN is
// blocked by the egress proxy), but the VM ships a Hatch Chromium at
// /opt/meta-chromium/chrome. It refuses to start without a WebGL domain
// policy, so generate the all-origins policy file at runtime and pass
// its SHA-256 — the same contract the browser harness uses. Override
// with CHROME_PATH / CHROME_POLICY_FILE if your environment differs.
const CHROME_PATH = process.env.CHROME_PATH || '/opt/meta-chromium/chrome';

function chromeArgs() {
  // --allow-file-access-from-files: the dashboard is loaded from file://
  // and its ES-module bundle must be readable from there. No LNA flags:
  // they do not switch the forced-on navigation checks off in this build.
  const args = ['--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage',
    '--allow-file-access-from-files'];
  if (fs.existsSync(CHROME_PATH)) {
    const policyPath = path.join(os.tmpdir(), 'hatch-webgl-policy.txt');
    fs.writeFileSync(policyPath, 'hatch-webgl-all-origins-v1\n');
    const sha = crypto.createHash('sha256')
      .update(fs.readFileSync(policyPath)).digest('hex');
    args.push(`--hatch-webgl-allowed-domains-file=${policyPath}`);
    args.push(`--hatch-webgl-allowed-domains-sha256=${sha}`);
  }
  return args;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function patchRollout(key, pct) {
  const res = await fetch(`${CP}/api/flags/${encodeURIComponent(key)}/rollout`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ percentage: pct, actor: 'demo' }),
  });
  if (!res.ok) throw new Error(`rollout PATCH failed: ${res.status}`);
}

async function waitForText(page, text, timeout = 15000) {
  await page.waitForFunction(
    (t) => document.body.innerText.includes(t),
    text,
    { timeout },
  );
}

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  // No egress proxy for the browser: it would try to tunnel localhost
  // through it and fail. The dashboard only talks to localhost services.
  const env = { ...process.env };
  for (const k of ['http_proxy', 'https_proxy', 'HTTP_PROXY', 'HTTPS_PROXY',
    'all_proxy', 'ALL_PROXY']) delete env[k];
  const browser = await chromium.launch({
    executablePath: fs.existsSync(CHROME_PATH) ? CHROME_PATH : undefined,
    env,
    args: chromeArgs(),
  });
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  page.on('pageerror', (e) => console.log('page error:', String(e)));

  await page.goto(DASHBOARD, { waitUntil: 'domcontentloaded' });
  await waitForText(page, 'checkout-redesign');
  await waitForText(page, 'config version');
  await sleep(800);
  await page.screenshot({ path: path.join(OUT, '01-dashboard.png') });
  console.log('frame 1: dashboard loaded from the live SSE stream');

  // Frame 2: change the rollout via the API; the dashboard must update
  // live through the gateway SSE stream — no refresh.
  await patchRollout('checkout-redesign', 50);
  await waitForText(page, 'Rollout 50%');
  await sleep(500);
  await page.screenshot({ path: path.join(OUT, '02-rollout-50.png') });
  console.log('frame 2: rollout changed to 50%, dashboard updated live');

  // Frame 3: the AI risk agent proposes a guarded rollout increase.
  await page.getByRole('button', { name: 'Create guarded proposal' }).click();
  await waitForText(page, 'CONTINUE_ROLLOUT');
  await waitForText(page, 'Approve');
  await sleep(500);
  await page.screenshot({ path: path.join(OUT, '03-proposal.png') });
  console.log('frame 3: AI proposal — CONTINUE_ROLLOUT, pending approval');

  // Frame 4: approve the proposal — the command flows AI -> control plane
  // -> gateway -> dashboard, and the flag moves to 75% (+25% cap).
  await page.getByRole('button', { name: 'Approve' }).click();
  await waitForText(page, 'Approved');
  await waitForText(page, 'Rollout 75%');
  await sleep(500);
  await page.screenshot({ path: path.join(OUT, '04-approved-75.png') });
  console.log('frame 4: approved — rollout now 75%, audit-logged');

  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
