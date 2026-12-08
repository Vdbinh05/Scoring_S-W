#!/usr/bin/env node
/**
 * RECONSTRUCTED Deterministic Playwright Chromium Probe for FE-06-01 (P1)
 *
 * Provenance: RECONSTRUCTED on Machine 2.
 * Historical Machine-1 script `D:\Code Web\sw-audit-06-20261207\evidence\fe\probe06-extra.cjs`
 * is `ORIGINAL_HARNESS_UNAVAILABLE` on Machine 2.
 *
 * Scenario (Section 4 — FE-06-01):
 *   "Clear Draft must invalidate a not-yet-dispatched submit intent"
 *   1. Authenticate synthetic user on `/writing/task2`, wait for hydration ready,
 *      seed synthetic Draft A (`synthetic_input; not an accuracy measurement` + essay text A).
 *   2. Install explicit deterministic barrier on `File.prototype.arrayBuffer` via `page.evaluate`
 *      (`window.__holdArrayBuffer` / `window.__releaseArrayBuffer` + `window.__arrayBufferHeld` promise).
 *   3. Select `.txt` file (`setInputFiles`), await `window.__arrayBufferHeld` confirming `arrayBuffer()`
 *      is paused inside the barrier.
 *   4. Trigger Submit (`[data-testid="submit-essay-button"]` click if enabled, or form submit event
 *      to verify handler-level protection if UI disables button), then click
 *      `[data-testid="clear-draft-button"]` BEFORE releasing `arrayBuffer()`.
 *   5. Release `window.__releaseArrayBuffer()`, wait deterministically for in-flight fetches and
 *      render frames to settle, and inspect captured `POST /api/v1/submissions` count and editor state.
 *   6. Assert GREEN expectation: `canceledIntentPostCount === 0`, editor empty immediately and after
 *      reload, and subsequent Draft B positive control submits cleanly (`1` POST with Draft B).
 *      Exits non-zero (1) on RED, 0 on GREEN.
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

const DRAFT_A =
  'synthetic_input; not an accuracy measurement\r\n' +
  'Draft A essay before Clear Draft: public transit investment reduces metropolitan congestion.';

const FILE_TXT_BODY =
  'synthetic_input; not an accuracy measurement\r\n' +
  'Uploaded replacement text file paused inside File.prototype.arrayBuffer barrier.';

const DRAFT_B_CONTROL =
  'synthetic_input; not an accuracy measurement\r\n' +
  'Draft B positive control essay written and submitted cleanly after Clear Draft.';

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

function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    req.on('data', (chunk) => chunks.push(chunk));
    req.on('end', () => {
      const raw = Buffer.concat(chunks).toString('utf8');
      if (!raw) return resolve(null);
      try {
        resolve(JSON.parse(raw));
      } catch (err) {
        reject(err);
      }
    });
    req.on('error', reject);
  });
}

function startLocalHttpStubServer(port) {
  const capturedSubmissions = [];
  const capturedAssessments = [];
  const requestLog = [];
  let subSeq = 0;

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

    try {
      if (req.method === 'GET' && url.pathname === '/api/v1/capabilities') {
        return sendJson(200, {
          contract_version: 'sw-api-v1',
          features: [
            {
              id: 'writing.task2.scoring',
              skill: 'writing',
              task: 'task2',
              status: 'ready',
              reason: 'Local HTTP stub ready for synthetic probe.',
              modes: ['daily', 'advanced'],
            },
            {
              id: 'writing.task1.scoring',
              skill: 'writing',
              task: 'task1',
              status: 'unavailable',
              reason: 'Task 1 gated in v1.',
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
        return sendJson(200, {
          user: SYNTHETIC_USER,
          csrf_token: 'csrf_probe_fe06_01',
          expires_at: '2099-12-31T23:59:59Z',
        });
      }

      if (req.method === 'GET' && url.pathname === '/api/v1/auth/csrf') {
        return sendJson(200, { csrf_token: 'csrf_probe_fe06_01' });
      }

      if (req.method === 'POST' && url.pathname === '/api/v1/submissions') {
        subSeq += 1;
        const body = await readJsonBody(req);
        const submissionId = `01939b10-4a00-7000-8000-${String(subSeq).padStart(12, '0')}`;
        capturedSubmissions.push({
          seq: subSeq,
          ts: new Date().toISOString(),
          submissionId,
          idempotencyKey: req.headers['idempotency-key'] || null,
          csrfToken: req.headers['x-csrf-token'] || null,
          body,
        });
        return sendJson(201, { submission_id: submissionId });
      }

      if (req.method === 'POST' && url.pathname === '/api/v1/assessments') {
        const body = await readJsonBody(req);
        const idx = capturedAssessments.length + 1;
        const assessmentId = `01939b10-4b00-7000-8000-${String(idx).padStart(12, '0')}`;
        const jobId = `01939b10-4c00-7000-8000-${String(idx).padStart(12, '0')}`;
        capturedAssessments.push({
          idx,
          assessmentId,
          jobId,
          submissionId: body?.submission_id ?? null,
        });
        return sendJson(202, {
          assessment_id: assessmentId,
          job_id: jobId,
        });
      }

      if (req.method === 'GET' && url.pathname.startsWith('/api/v1/jobs/')) {
        const jobId = decodeURIComponent(url.pathname.replace('/api/v1/jobs/', ''));
        const match = capturedAssessments.find((a) => a.jobId === jobId);
        return sendJson(200, {
          job_id: jobId,
          assessment_id: match?.assessmentId ?? '01939b10-4b00-7000-8000-000000000001',
          state: 'deferred',
          reason_code: 'missing_credentials',
        });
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
    } catch (err) {
      return sendJson(500, {
        error: {
          code: 'stub_internal_error',
          message: err instanceof Error ? err.message : String(err),
          retryable: false,
          request_id: 'req_500',
        },
      });
    }
  });

  return new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, '127.0.0.1', () => {
      resolve({
        server,
        capturedSubmissions,
        capturedAssessments,
        requestLog,
        close: () =>
          new Promise((resClose) => {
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
  const distDirName = '.next-probe-fe-06-01';
  const distDirPath = path.join(WEB_DIR, distDirName);
  const origTsconfigBytes = fs.existsSync(TSCONFIG_PATH)
    ? fs.readFileSync(TSCONFIG_PATH)
    : null;

  let stub = null;
  let nextProc = null;
  let browser = null;
  const nextLogs = [];

  try {
    console.log(`[FE-06-01][RECONSTRUCTED] Starting local HTTP stub API on ${STUB_ORIGIN} ...`);
    stub = await startLocalHttpStubServer(STUB_PORT);

    fs.rmSync(distDirPath, { recursive: true, force: true });
    console.log(`[FE-06-01][RECONSTRUCTED] Starting next dev on ${NEXT_ORIGIN} -> upstream ${STUB_ORIGIN} ...`);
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
    console.log('[FE-06-01][RECONSTRUCTED] next dev ready. Launching headless Chromium ...');

    browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({
      viewport: { width: 1440, height: 900 },
    });
    const page = await context.newPage();

    // 1. Navigate to /writing/task2 and wait for authenticated session hydration
    await page.goto(`${NEXT_ORIGIN}/writing/task2`, { waitUntil: 'domcontentloaded' });
    await page.getByTestId('active-session-card').waitFor({ state: 'visible', timeout: 30_000 });

    const editor = page.getByTestId('essay-editor-textarea');
    const fileInput = page.getByTestId('load-raw-txt-input');
    const submitBtn = page.getByTestId('submit-essay-button');
    const clearBtn = page.getByTestId('clear-draft-button');

    // Wait until Submit button is hydrated (sessionLoading === false & capabilities loaded)
    await page.waitForFunction(
      () => {
        const btn = document.querySelector('[data-testid="submit-essay-button"]');
        return Boolean(btn && !btn.hasAttribute('disabled'));
      },
      undefined,
      { timeout: 15_000 },
    );

    // Seed synthetic Draft A
    await editor.fill(DRAFT_A);
    const seededEditorValue = await editor.inputValue();

    // 2. Install explicit deterministic barrier on File.prototype.arrayBuffer + in-flight fetch tracker
    await page.evaluate(() => {
      const origArrayBuffer = File.prototype.arrayBuffer;
      let releaseFn = null;
      let heldResolve = null;

      window.__isArrayBufferHeld = false;
      window.__arrayBufferHeld = new Promise((res) => {
        heldResolve = res;
      });
      window.__holdArrayBuffer = true;
      window.__releaseArrayBuffer = () => {
        window.__holdArrayBuffer = false;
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

      const origFetch = window.fetch.bind(window);
      window.__inFlightFetchCount = 0;
      window.fetch = async (...args) => {
        window.__inFlightFetchCount += 1;
        try {
          return await origFetch(...args);
        } finally {
          window.__inFlightFetchCount -= 1;
        }
      };
      window.__waitForClientIdle = async () => {
        await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
        while (window.__inFlightFetchCount > 0) {
          await new Promise((r) => requestAnimationFrame(r));
        }
        await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
      };
    });

    // 3. Select .txt file and wait until window.__arrayBufferHeld confirms arrayBuffer() is paused
    await fileInput.setInputFiles({
      name: 'held-fe-06-01.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(FILE_TXT_BODY, 'utf8'),
    });

    const heldMeta = await page.evaluate(() => window.__arrayBufferHeld);
    console.log('[FE-06-01][RECONSTRUCTED] File.prototype.arrayBuffer paused at barrier:', heldMeta);

    // 4. Trigger Submit while arrayBuffer() is paused, then click Clear Draft BEFORE releasing arrayBuffer()
    const submitDisabledDuringFileRead = await submitBtn.isDisabled();
    let submitTriggerMethod = 'button_click';
    if (!submitDisabledDuringFileRead) {
      await submitBtn.click();
    } else {
      submitTriggerMethod = 'form_submit_event_on_disabled_button';
      await page.evaluate(() => {
        const btn = document.querySelector('[data-testid="submit-essay-button"]');
        const form = btn?.closest('form');
        form?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      });
    }

    await clearBtn.click();
    const editorImmediatelyAfterClear = await editor.inputValue();
    const postsBeforeRelease = stub.capturedSubmissions.length;

    // 5. Release File.prototype.arrayBuffer barrier and wait deterministically for network/UI settle
    await page.evaluate(() => window.__releaseArrayBuffer());
    await page.evaluate(() => window.__waitForClientIdle());

    const canceledIntentPostCount = stub.capturedSubmissions.length;
    const canceledIntentPayloads = stub.capturedSubmissions.map((s) => ({
      seq: s.seq,
      idempotencyKey: s.idempotencyKey,
      answerPreview: typeof s.body?.answer === 'string' ? s.body.answer.slice(0, 140) : null,
      matchesClearedDraftA:
        typeof s.body?.answer === 'string' &&
        s.body.answer.replace(/\r\n/g, '\n') === DRAFT_A.replace(/\r\n/g, '\n'),
    }));
    const editorAfterRelease = await editor.inputValue();
    const storedDraftAfterRelease = await page.evaluate((uid) => {
      const raw = localStorage.getItem(
        `ielts_ai_lab:v1:draft:${encodeURIComponent(uid)}:writing:task2:wt2-urban-transit-01`,
      );
      return raw ? JSON.parse(raw) : null;
    }, SYNTHETIC_USER.user_id);

    // Reload verification: draft stays empty after reload with zero extra background POSTs
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.getByTestId('active-session-card').waitFor({ state: 'visible', timeout: 30_000 });
    await page.waitForFunction(
      () => {
        const btn = document.querySelector('[data-testid="submit-essay-button"]');
        return Boolean(btn && !btn.hasAttribute('disabled'));
      },
      undefined,
      { timeout: 15_000 },
    );
    const editorAfterReload = await editor.inputValue();
    const postCountAfterReload = stub.capturedSubmissions.length;

    // Positive control: valid new Draft B after Clear can still be submitted once cleanly
    const countBeforeControlB = stub.capturedSubmissions.length;
    await editor.fill(DRAFT_B_CONTROL);
    await submitBtn.click();
    await page.waitForFunction(
      () => {
        const tracker = document.querySelector('[data-testid="job-state-label"]');
        return Boolean(tracker && tracker.textContent);
      },
      undefined,
      { timeout: 15_000 },
    );
    const controlBPosts = stub.capturedSubmissions.slice(countBeforeControlB);
    const controlBPassed =
      controlBPosts.length === 1 &&
      typeof controlBPosts[0]?.body?.answer === 'string' &&
      controlBPosts[0].body.answer.replace(/\r\n/g, '\n') ===
        DRAFT_B_CONTROL.replace(/\r\n/g, '\n');

    const greenPassed =
      canceledIntentPostCount === 0 &&
      postCountAfterReload === 0 &&
      editorImmediatelyAfterClear === '' &&
      editorAfterRelease === '' &&
      editorAfterReload === '' &&
      (storedDraftAfterRelease === null || storedDraftAfterRelease.answerText === '') &&
      controlBPassed;

    const report = {
      ticket: 'FE-06-01',
      severity: 'P1',
      provenance: 'RECONSTRUCTED',
      originalHarnessStatus: 'ORIGINAL_HARNESS_UNAVAILABLE',
      timestamp: new Date().toISOString(),
      ports: { stubApiPort: STUB_PORT, nextDevPort: NEXT_PORT },
      verdict: greenPassed ? 'GREEN_PASS' : 'RED_REPRODUCED',
      assertions: {
        expectedCanceledIntentPostCount: 0,
        actualCanceledIntentPostCount: canceledIntentPostCount,
        postsBeforeBarrierRelease: postsBeforeRelease,
        postCountAfterReload,
        submitDisabledDuringFileRead,
        submitTriggerMethod,
        seededEditorNonEmpty: seededEditorValue.length > 0,
        editorImmediatelyAfterClear,
        editorAfterRelease,
        editorAfterReload,
        storedDraftAnswerAfterRelease: storedDraftAfterRelease?.answerText ?? null,
        canceledIntentPayloads,
        positiveControlDraftB: {
          passed: controlBPassed,
          postCount: controlBPosts.length,
        },
      },
    };

    if (JSON_OUT_PATH) {
      fs.mkdirSync(path.dirname(JSON_OUT_PATH), { recursive: true });
      fs.writeFileSync(JSON_OUT_PATH, JSON.stringify(report, null, 2) + '\n', 'utf8');
    }

    console.log('[FE-06-01][RECONSTRUCTED] Probe Report:\n' + JSON.stringify(report, null, 2));

    if (!greenPassed) {
      console.error(
        `[FE-06-01][RED] Expected 0 POST /api/v1/submissions after Clear Draft, but observed ${canceledIntentPostCount} POST(s) while editor was empty.`,
      );
      process.exitCode = 1;
    } else {
      console.log('[FE-06-01][GREEN] Canceled submit intent produced 0 POSTs and Draft B positive control succeeded.');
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
  console.error('[FE-06-01][FATAL]', err);
  process.exitCode = 2;
});
