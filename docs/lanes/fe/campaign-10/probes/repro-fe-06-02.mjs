#!/usr/bin/env node
/**
 * RECONSTRUCTED Deterministic Playwright Chromium Probe for FE-06-02 (P2)
 *
 * Provenance: RECONSTRUCTED on Machine 2.
 * Historical Machine-1 script `D:\Code Web\sw-audit-06-20261207\evidence\fe\probe06-hydration.cjs`
 * is `ORIGINAL_HARNESS_UNAVAILABLE` on Machine 2.
 *
 * Scenario (Section 4 — FE-06-02):
 *   "Do not accept an upload during hydration and silently discard it"
 *   1. Sign in synthetic user on `/writing/task2` (confirm hydrated active session).
 *   2. Reload `/writing/task2` while intercepting and holding `GET /api/v1/auth/me` with an
 *      explicit barrier at the local HTTP stub API AND holding `File.prototype.arrayBuffer`
 *      with an explicit barrier in the browser.
 *   3. While `GET /api/v1/auth/me` is paused (`sessionLoading === true`), check whether
 *      `[data-testid="load-raw-txt-input"]` is disabled:
 *      - Branch A (NOT disabled — buggy behavior at `de5823f091deb5ad6ffd92f0f0aee21b590334aa`
 *        OR Stage 02 deferred-ownership fix):
 *        Attach `.txt` file via `setInputFiles`, wait for `arrayBuffer` hold, release `/api/v1/auth/me`
 *        so auth settles to the signed-in user, then release `arrayBuffer`.
 *        GREEN requires exact `.txt` content (preserving CRLF + Unicode) delivered to the signed-in
 *        user's editor and scoped storage with ZERO `__guest__` leak, persisting across reload.
 *        On `de5823f...`, the uploaded `.txt` is silently lost -> FAILS (RED, exit 1).
 *      - Branch B (DISABLED during `sessionLoading` — Stage 02 preferred fix):
 *        Verify accessible hydration explanation is exposed in the UI while disabled, release
 *        `/api/v1/auth/me`, verify `[data-testid="load-raw-txt-input"]` enables once auth settles,
 *        then attach `.txt` file and verify exact CRLF + Unicode delivery to the signed-in user's
 *        editor and scoped storage with ZERO `__guest__` leak and clean reload persistence.
 */

import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const CAMPAIGN_ROOT = path.resolve(__dirname, '..', '..');
const WEB_DIR = path.join(CAMPAIGN_ROOT, 'fe', 'apps', 'web');
const TSCONFIG_PATH = path.join(WEB_DIR, 'tsconfig.json');

const requireFromWeb = createRequire(path.join(WEB_DIR, 'package.json'));
const { chromium } = requireFromWeb('@playwright/test');

const STUB_PORT = Number(process.env.PROBE_STUB_API_PORT || 3230);
const NEXT_PORT = Number(process.env.PROBE_NEXT_PORT || 3231);
const STUB_ORIGIN = `http://127.0.0.1:${STUB_PORT}`;
const NEXT_ORIGIN = `http://127.0.0.1:${NEXT_PORT}`;

const jsonOutIdx = process.argv.indexOf('--json-out');
const JSON_OUT_PATH =
  jsonOutIdx !== -1 && process.argv[jsonOutIdx + 1]
    ? path.resolve(process.argv[jsonOutIdx + 1])
    : null;

const SYNTHETIC_USER = {
  user_id: '01939b10-4a00-7000-8000-000000000071',
  email: 'learner1@example.invalid',
  display_name: 'Learner One (Synthetic)',
  locale: 'vi',
};

const UPLOADED_TXT =
  'synthetic_input; not an accuracy measurement\r\n' +
  'Vie\u0323\u0302t Nam 🌍 hydration boundary upload essay for authenticated learner.\r\n' +
  'Third line preserving exact CRLF.';

const FORBIDDEN_PROVIDER_ENV_KEYS = [
  'GROQ_API_KEY',
  'GEMINI_API_KEY',
  'OPENROUTER_API_KEY',
  'AZURE_SPEECH_KEY',
  'BYOK_MASTER_KEY_B64',
  'CLAUDE_API_KEY',
];

function createSanitizedEnv(extra = {}) {
  const env = { ...process.env };
  for (const key of FORBIDDEN_PROVIDER_ENV_KEYS) {
    delete env[key];
  }
  delete env.NEXT_PUBLIC_API_MODE;
  delete env.NEXT_PUBLIC_API_BASE_URL;
  return { ...env, ...extra };
}

function startControllableAuthStubServer(port) {
  let holdNextAuthMe = false;
  let authMeEnteredResolve = null;
  let authMeReleaseFn = null;
  const requestLog = [];

  function armAuthMeBarrier() {
    holdNextAuthMe = true;
    let releaseGate = null;
    const heldPromise = new Promise((res) => {
      authMeEnteredResolve = res;
    });
    const gatePromise = new Promise((res) => {
      releaseGate = res;
    });
    authMeReleaseFn = () => {
      holdNextAuthMe = false;
      if (releaseGate) {
        const fn = releaseGate;
        releaseGate = null;
        fn();
      }
    };
    return {
      heldPromise,
      gatePromise,
      release: () => authMeReleaseFn?.(),
    };
  }

  let activeBarrier = null;

  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url || '/', `http://127.0.0.1:${port}`);
    requestLog.push({
      ts: new Date().toISOString(),
      method: req.method,
      path: url.pathname,
    });

    const sendJson = (status, payload) => {
      const body = JSON.stringify(payload);
      res.writeHead(status, {
        'Content-Type': 'application/json; charset=utf-8',
        'Cache-Control': 'no-store',
      });
      res.end(body);
    };

    if (req.method === 'GET' && url.pathname === '/api/v1/capabilities') {
      return sendJson(200, {
        contract_version: 'sw-api-v1',
        features: [
          {
            id: 'writing.task2.scoring',
            skill: 'writing',
            task: 'task2',
            status: 'ready',
            reason: 'Local HTTP stub ready for FE-06-02 hydration probe.',
            modes: ['daily', 'advanced'],
          },
        ],
        providers: [
          {
            provider_id: 'deterministic-synthetic-stub',
            modality: 'text',
            status: 'experimental',
            reason: 'Local synthetic stub',
            requires_cloud_consent: false,
            supports_byok: false,
          },
        ],
      });
    }

    if (req.method === 'GET' && url.pathname === '/api/v1/auth/me') {
      if (holdNextAuthMe && activeBarrier) {
        if (authMeEnteredResolve) {
          const notify = authMeEnteredResolve;
          authMeEnteredResolve = null;
          notify({ ts: new Date().toISOString() });
        }
        await activeBarrier.gatePromise;
      }
      return sendJson(200, {
        user: SYNTHETIC_USER,
        csrf_token: 'csrf_probe_fe06_02',
        expires_at: '2099-12-31T23:59:59Z',
      });
    }

    if (req.method === 'GET' && url.pathname === '/api/v1/auth/csrf') {
      return sendJson(200, { csrf_token: 'csrf_probe_fe06_02' });
    }

    if (req.method === 'GET' && url.pathname === '/api/v1/admin/providers') {
      return sendJson(403, {
        error: {
          code: 'forbidden',
          message: 'Learner session is not admin',
          retryable: false,
          request_id: 'req_admin_403',
        },
      });
    }

    return sendJson(404, {
      error: {
        code: 'not_found',
        message: `Unhandled stub route ${req.method} ${url.pathname}`,
        retryable: false,
        request_id: 'req_404',
      },
    });
  });

  return new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, '127.0.0.1', () => {
      resolve({
        server,
        requestLog,
        armNextAuthMeHold: () => {
          activeBarrier = armAuthMeBarrier();
          return activeBarrier;
        },
        close: () =>
          new Promise((resClose) => {
            activeBarrier?.release();
            server.close(() => resClose());
          }),
      });
    });
  });
}

async function waitForHttpReady(url, timeoutMs = 90_000) {
  const deadline = Date.now() + timeoutMs;
  let lastErr = null;
  while (Date.now() < deadline) {
    try {
      const resp = await fetch(url);
      if (resp.status < 500) {
        await resp.arrayBuffer();
        return;
      }
    } catch (err) {
      lastErr = err;
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`Timed out waiting for ${url} (${lastErr?.message ?? 'no response'})`);
}

function killProcessTree(child) {
  if (!child || child.pid === undefined) return;
  if (process.platform === 'win32') {
    spawnSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], {
      stdio: 'ignore',
    });
  } else {
    try {
      child.kill('SIGKILL');
    } catch {
      // already exited
    }
  }
}

async function main() {
  const distDirName = '.next-probe-fe-06-02';
  const distDirPath = path.join(WEB_DIR, distDirName);
  const origTsconfigBytes = fs.existsSync(TSCONFIG_PATH)
    ? fs.readFileSync(TSCONFIG_PATH)
    : null;

  let stub = null;
  let nextProc = null;
  let browser = null;
  const nextLogs = [];

  try {
    console.log(`[FE-06-02][RECONSTRUCTED] Starting local HTTP stub API on ${STUB_ORIGIN} ...`);
    stub = await startControllableAuthStubServer(STUB_PORT);

    fs.rmSync(distDirPath, { recursive: true, force: true });
    console.log(`[FE-06-02][RECONSTRUCTED] Starting next dev on ${NEXT_ORIGIN} -> upstream ${STUB_ORIGIN} ...`);
    nextProc = spawn(
      process.execPath,
      ['./node_modules/next/dist/bin/next', 'dev', '-H', '127.0.0.1', '-p', String(NEXT_PORT)],
      {
        cwd: WEB_DIR,
        env: createSanitizedEnv({
          NEXT_DIST_DIR: distDirName,
          SW_API_UPSTREAM_ORIGIN: STUB_ORIGIN,
        }),
        stdio: ['ignore', 'pipe', 'pipe'],
      },
    );
    nextProc.stdout.on('data', (d) => nextLogs.push(d.toString('utf8')));
    nextProc.stderr.on('data', (d) => nextLogs.push(d.toString('utf8')));

    await waitForHttpReady(`${NEXT_ORIGIN}/writing/task2`, 90_000);
    console.log('[FE-06-02][RECONSTRUCTED] next dev ready. Launching headless Chromium ...');

    browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({
      viewport: { width: 1440, height: 900 },
    });

    // Install deterministic File.prototype.arrayBuffer barrier hook across reloads
    await context.addInitScript(() => {
      const origArrayBuffer = File.prototype.arrayBuffer;
      let releaseFn = null;
      let heldResolve = null;

      window.__isArrayBufferHeld = false;
      window.__arrayBufferHeld = new Promise((res) => {
        heldResolve = res;
      });
      window.__holdArrayBuffer = Boolean(
        sessionStorage.getItem('__probe_hold_array_buffer') === '1',
      );
      window.__releaseArrayBuffer = () => {
        window.__holdArrayBuffer = false;
        sessionStorage.removeItem('__probe_hold_array_buffer');
        if (releaseFn) {
          const fn = releaseFn;
          releaseFn = null;
          fn();
        }
      };

      File.prototype.arrayBuffer = function (...args) {
        if (!window.__holdArrayBuffer) {
          return origArrayBuffer.apply(this, args);
        }
        window.__isArrayBufferHeld = true;
        if (heldResolve) {
          heldResolve({ fileName: this.name, size: this.size });
          heldResolve = null;
        }
        return new Promise((resolve, reject) => {
          releaseFn = () => {
            window.__isArrayBufferHeld = false;
            origArrayBuffer.apply(this, args).then(resolve, reject);
          };
        });
      };
    });

    const page = await context.newPage();

    // 1. Sign in / establish authenticated session on /writing/task2
    await page.goto(`${NEXT_ORIGIN}/writing/task2`, { waitUntil: 'domcontentloaded' });
    await page.getByTestId('active-session-card').waitFor({ state: 'visible', timeout: 30_000 });

    // 2. Arm BOTH barriers (GET /api/v1/auth/me barrier + File.prototype.arrayBuffer barrier) and reload
    const authBarrier = stub.armNextAuthMeHold();
    await page.evaluate(() => {
      sessionStorage.setItem('__probe_hold_array_buffer', '1');
    });

    await page.reload({ waitUntil: 'domcontentloaded' });
    const fileInput = page.getByTestId('load-raw-txt-input');
    const editor = page.getByTestId('essay-editor-textarea');
    await fileInput.waitFor({ state: 'attached', timeout: 30_000 });

    // Deterministically wait until GET /api/v1/auth/me has arrived at stub server and is PAUSED
    const authHeldMeta = await authBarrier.heldPromise;
    console.log('[FE-06-02][RECONSTRUCTED] GET /api/v1/auth/me paused at barrier:', authHeldMeta);

    // Confirm submit button is disabled during sessionLoading (proving React is in sessionLoading state)
    const submitDisabledDuringHydration = await page
      .getByTestId('submit-essay-button')
      .isDisabled();
    const inputDisabledDuringHydration = await fileInput.isDisabled();

    // Inspect accessible hydration explanation associated with the file input or live hydration status
    const hydrationExplanationInfo = await page.evaluate(() => {
      const input = document.querySelector('[data-testid="load-raw-txt-input"]');
      const describedByIds = (input?.getAttribute('aria-describedby') || '')
        .split(/\s+/)
        .filter(Boolean);
      const describedText = describedByIds
        .map((id) => document.getElementById(id)?.textContent?.trim() || '')
        .filter(Boolean)
        .join(' | ');
      const statusTexts = Array.from(
        document.querySelectorAll('[role="status"], [data-testid*="hydration"], [data-testid*="session"]'),
      )
        .map((el) => el.textContent?.trim() || '')
        .filter(Boolean)
        .join(' | ');
      const combined = `${describedText} || ${statusTexts}`;
      const hydrationPattern =
        /(khôi phục phiên|đang tải phiên|khởi tạo phiên|đồng bộ phiên|xác thực phiên|kiểm tra phiên|phiên đăng nhập|phiên làm việc|restoring session|loading session|verifying session|checking session|syncing session|session.*restor|hydrat)/i;
      return {
        describedText,
        hasAccessibleHydrationMessage: hydrationPattern.test(combined),
      };
    });

    let branchExecuted = '';
    let arrayBufferHeldDuringHydration = false;
    let enabledAfterAuthSettled = false;

    if (!inputDisabledDuringHydration) {
      // Branch A: File input is NOT disabled during sessionLoading
      branchExecuted = 'accepted_during_hydration';

      await fileInput.setInputFiles({
        name: 'hydration-race-fe-06-02.txt',
        mimeType: 'text/plain',
        buffer: Buffer.from(UPLOADED_TXT, 'utf8'),
      });

      await page.evaluate(() => window.__arrayBufferHeld);
      arrayBufferHeldDuringHydration = true;
      console.log('[FE-06-02][RECONSTRUCTED] File.prototype.arrayBuffer paused while /auth/me still held.');

      // Release GET /api/v1/auth/me so session settles to SYNTHETIC_USER
      authBarrier.release();
      await page.getByTestId('active-session-card').waitFor({ state: 'visible', timeout: 15_000 });

      // Release File.prototype.arrayBuffer after auth settled
      await page.evaluate(() => window.__releaseArrayBuffer());
      await page.evaluate(
        () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))),
      );
    } else {
      // Branch B: File input IS disabled during sessionLoading (preferred Stage 02 fix)
      branchExecuted = 'disabled_during_hydration_with_guard';

      // Clear arrayBuffer hold flag before post-hydration upload
      await page.evaluate(() => window.__releaseArrayBuffer());

      // Release GET /api/v1/auth/me and wait for hydration to complete & input to enable
      authBarrier.release();
      await page.getByTestId('active-session-card').waitFor({ state: 'visible', timeout: 15_000 });
      await page.waitForFunction(
        () => {
          const inp = document.querySelector('[data-testid="load-raw-txt-input"]');
          return Boolean(inp && !inp.hasAttribute('disabled'));
        },
        undefined,
        { timeout: 10_000 },
      );
      enabledAfterAuthSettled = !(await fileInput.isDisabled());

      // Perform valid upload immediately after /api/v1/auth/me settles
      await fileInput.setInputFiles({
        name: 'post-hydration-fe-06-02.txt',
        mimeType: 'text/plain',
        buffer: Buffer.from(UPLOADED_TXT, 'utf8'),
      });
      await page.waitForFunction(
        () => {
          const ta = document.querySelector('[data-testid="essay-editor-textarea"]');
          return Boolean(ta && 'value' in ta && ta.value.length > 0);
        },
        undefined,
        { timeout: 10_000 },
      );
    }

    const editorValueAfterSettle = await editor.inputValue();
    const expectedTextareaValue = UPLOADED_TXT.replace(/\r\n/g, '\n');

    const storageSnapshot = await page.evaluate((uid) => {
      const userKey = `ielts_ai_lab:v1:draft:${encodeURIComponent(uid)}:writing:task2:wt2-urban-transit-01`;
      const guestKey = `ielts_ai_lab:v1:draft:__guest__:writing:task2:wt2-urban-transit-01`;
      const userRaw = localStorage.getItem(userKey);
      const guestRaw = localStorage.getItem(guestKey);
      return {
        userAnswerText: userRaw ? JSON.parse(userRaw).answerText : null,
        guestDraftRaw: guestRaw,
      };
    }, SYNTHETIC_USER.user_id);

    // Reload without holding auth/me to verify persistence under authenticated user scope
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.getByTestId('active-session-card').waitFor({ state: 'visible', timeout: 15_000 });
    await page.waitForFunction(
      () => {
        const btn = document.querySelector('[data-testid="submit-essay-button"]');
        return Boolean(btn && !btn.hasAttribute('disabled'));
      },
      undefined,
      { timeout: 15_000 },
    );
    const editorValueAfterSecondReload = await editor.inputValue();
    const persistedUserAnswerAfterReload = await page.evaluate((uid) => {
      const userKey = `ielts_ai_lab:v1:draft:${encodeURIComponent(uid)}:writing:task2:wt2-urban-transit-01`;
      const userRaw = localStorage.getItem(userKey);
      return userRaw ? JSON.parse(userRaw).answerText : null;
    }, SYNTHETIC_USER.user_id);

    const exactUserScopeDelivered =
      editorValueAfterSettle === expectedTextareaValue &&
      storageSnapshot.userAnswerText === UPLOADED_TXT &&
      storageSnapshot.guestDraftRaw === null &&
      editorValueAfterSecondReload === expectedTextareaValue &&
      persistedUserAnswerAfterReload === UPLOADED_TXT;

    const greenPassed =
      branchExecuted === 'disabled_during_hydration_with_guard'
        ? hydrationExplanationInfo.hasAccessibleHydrationMessage &&
          enabledAfterAuthSettled &&
          exactUserScopeDelivered
        : exactUserScopeDelivered;

    const report = {
      ticket: 'FE-06-02',
      severity: 'P2',
      provenance: 'RECONSTRUCTED',
      originalHarnessStatus: 'ORIGINAL_HARNESS_UNAVAILABLE',
      timestamp: new Date().toISOString(),
      ports: { stubApiPort: STUB_PORT, nextDevPort: NEXT_PORT },
      verdict: greenPassed ? 'GREEN_PASS' : 'RED_REPRODUCED',
      branchExecuted,
      assertions: {
        submitDisabledDuringHydration,
        inputDisabledDuringHydration,
        hasAccessibleHydrationMessage:
          hydrationExplanationInfo.hasAccessibleHydrationMessage,
        inputDescribedByTextDuringHydration: hydrationExplanationInfo.describedText,
        arrayBufferHeldDuringHydration,
        enabledAfterAuthSettled,
        editorMatchesUploadedTxt: editorValueAfterSettle === expectedTextareaValue,
        actualEditorLength: editorValueAfterSettle.length,
        exactCrlfUnicodeInUserStorage: storageSnapshot.userAnswerText === UPLOADED_TXT,
        actualUserStorageAnswer: storageSnapshot.userAnswerText,
        zeroGuestStorageLeak: storageSnapshot.guestDraftRaw === null,
        persistedAcrossReload: persistedUserAnswerAfterReload === UPLOADED_TXT,
      },
    };

    if (JSON_OUT_PATH) {
      fs.mkdirSync(path.dirname(JSON_OUT_PATH), { recursive: true });
      fs.writeFileSync(JSON_OUT_PATH, JSON.stringify(report, null, 2) + '\n', 'utf8');
    }

    console.log('[FE-06-02][RECONSTRUCTED] Probe Report:\n' + JSON.stringify(report, null, 2));

    if (!greenPassed) {
      console.error(
        `[FE-06-02][RED] File upload during auth hydration failed GREEN contract (branch=${branchExecuted}, editorLen=${editorValueAfterSettle.length}, userStorageNull=${storageSnapshot.userAnswerText === null}).`,
      );
      process.exitCode = 1;
    } else {
      console.log(
        `[FE-06-02][GREEN] Hydration upload contract satisfied via branch '${branchExecuted}'.`,
      );
      process.exitCode = 0;
    }
  } finally {
    if (browser) {
      try {
        await browser.close();
      } catch {
        // ignore
      }
    }
    if (nextProc) {
      killProcessTree(nextProc);
    }
    if (stub) {
      try {
        await stub.close();
      } catch {
        // ignore
      }
    }
    if (origTsconfigBytes !== null && fs.existsSync(TSCONFIG_PATH)) {
      const curBytes = fs.readFileSync(TSCONFIG_PATH);
      if (!curBytes.equals(origTsconfigBytes)) {
        fs.writeFileSync(TSCONFIG_PATH, origTsconfigBytes);
      }
    }
    try {
      fs.rmSync(distDirPath, { recursive: true, force: true });
    } catch {
      // ignore cleanup lock race on Windows
    }
  }
}

main().catch((err) => {
  console.error('[FE-06-02][FATAL]', err);
  process.exitCode = 2;
});
