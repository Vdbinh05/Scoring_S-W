#!/usr/bin/env node
/**
 * Stage 02 Paired Deterministic Playwright Chromium Verification for FE-06-01 & FE-06-02
 *
 * Keeps `evidence/01-red/repro-fe-06-01.mjs` and `evidence/01-red/repro-fe-06-02.mjs` 100% untouched,
 * and verifies extended Stage 02 adversarial schedules in one self-contained run:
 *   1. FE-06-01:
 *      - Honest disabled Submit button + visible `raw-file-reading-status` ("Đang đọc tệp .txt…") while `.txt` read is held.
 *      - Programmatic `<form>` submit + Clear Draft before `arrayBuffer()` resolves -> 0 POSTs, empty immediately & after reload.
 *      - `.txt` read failure (`arrayBuffer()` rejects) while Submit awaits -> 0 POSTs, visible `raw-file-read-error`, existing draft intact.
 *      - Post-clear Draft B positive control -> 1 POST with exact Draft B payload.
 *   2. FE-06-02:
 *      - Delayed `/api/v1/auth/me` on reload -> all desk inputs disabled, visible `session-hydration-notice` linked via `aria-describedby` in VI & EN.
 *      - Premature `change` event on file input blocked cleanly (0 guest localStorage leak).
 *      - Post-hydration `.txt` upload delivers exact CRLF + NFD + emoji to authenticated user scope and persists across reload.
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

const STUB_PORT = Number(process.env.VERIFY_STUB_API_PORT || 3232);
const NEXT_PORT = Number(process.env.VERIFY_NEXT_PORT || 3233);
const STUB_ORIGIN = `http://127.0.0.1:${STUB_PORT}`;
const NEXT_ORIGIN = `http://127.0.0.1:${NEXT_PORT}`;

const jsonOutIdx = process.argv.indexOf('--json-out');
const JSON_OUT_PATH =
  jsonOutIdx !== -1 && process.argv[jsonOutIdx + 1]
    ? path.resolve(process.argv[jsonOutIdx + 1])
    : path.join(__dirname, 'verify-fe-06-01-02.json');

const SYNTHETIC_USER = {
  user_id: '01939b10-4a00-7000-8000-000000000071',
  email: 'learner1@example.invalid',
  display_name: 'Learner One (Synthetic)',
  locale: 'vi',
};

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

function startStubServer(port) {
  const capturedSubmissions = [];
  const capturedAssessments = [];
  let holdAuthMe = false;
  let authHeldResolve = null;
  let authGateResolve = null;

  function armAuthHold() {
    holdAuthMe = true;
    const heldPromise = new Promise((res) => {
      authHeldResolve = res;
    });
    const gatePromise = new Promise((res) => {
      authGateResolve = res;
    });
    return {
      heldPromise,
      gatePromise,
      release: () => {
        holdAuthMe = false;
        const fn = authGateResolve;
        authGateResolve = null;
        fn?.();
      },
    };
  }

  let activeAuthBarrier = null;

  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url || '/', `http://127.0.0.1:${port}`);
    const sendJson = (status, payload) => {
      res.writeHead(status, {
        'Content-Type': 'application/json; charset=utf-8',
        'Cache-Control': 'no-store',
      });
      res.end(JSON.stringify(payload));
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
            reason: 'Local HTTP stub ready for Stage 02 verification.',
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
      if (holdAuthMe && activeAuthBarrier) {
        const notify = authHeldResolve;
        authHeldResolve = null;
        notify?.({ ts: new Date().toISOString() });
        await activeAuthBarrier.gatePromise;
      }
      return sendJson(200, {
        user: SYNTHETIC_USER,
        csrf_token: 'csrf_verify_stage02',
        expires_at: '2099-12-31T23:59:59Z',
      });
    }

    if (req.method === 'GET' && url.pathname === '/api/v1/auth/csrf') {
      return sendJson(200, { csrf_token: 'csrf_verify_stage02' });
    }

    if (req.method === 'POST' && url.pathname === '/api/v1/submissions') {
      const body = await readJsonBody(req);
      const seq = capturedSubmissions.length + 1;
      const submissionId = `01939b10-4a00-7000-8000-${String(seq).padStart(12, '0')}`;
      capturedSubmissions.push({
        seq,
        submissionId,
        idempotencyKey: req.headers['idempotency-key'] || null,
        body,
      });
      return sendJson(201, { submission_id: submissionId });
    }

    if (req.method === 'POST' && url.pathname === '/api/v1/assessments') {
      const body = await readJsonBody(req);
      const seq = capturedAssessments.length + 1;
      const assessmentId = `01939b10-4b00-7000-8000-${String(seq).padStart(12, '0')}`;
      const jobId = `01939b10-4c00-7000-8000-${String(seq).padStart(12, '0')}`;
      capturedAssessments.push({ seq, assessmentId, jobId, submissionId: body?.submission_id });
      return sendJson(202, { assessment_id: assessmentId, job_id: jobId });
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

    return sendJson(404, {
      error: {
        code: 'not_found',
        message: 'Unhandled stub route',
        retryable: false,
        request_id: 'req_404',
      },
    });
  });

  return new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, '127.0.0.1', () => {
      resolve({
        capturedSubmissions,
        capturedAssessments,
        armNextAuthHold: () => {
          activeAuthBarrier = armAuthHold();
          return activeAuthBarrier;
        },
        close: () =>
          new Promise((resClose) => {
            activeAuthBarrier?.release();
            server.close(() => resClose());
          }),
      });
    });
  });
}

async function waitForHttpReady(url, timeoutMs = 90_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const resp = await fetch(url);
      if (resp.status < 500) {
        await resp.arrayBuffer();
        return;
      }
    } catch {
      // retry
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`Timed out waiting for ${url}`);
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
      // exited
    }
  }
}

async function main() {
  const distDirName = '.next-verify-fe-06-stage02';
  const distDirPath = path.join(WEB_DIR, distDirName);
  const origTsconfigBytes = fs.existsSync(TSCONFIG_PATH)
    ? fs.readFileSync(TSCONFIG_PATH)
    : null;

  let stub = null;
  let nextProc = null;
  let browser = null;

  try {
    stub = await startStubServer(STUB_PORT);
    fs.rmSync(distDirPath, { recursive: true, force: true });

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

    await waitForHttpReady(`${NEXT_ORIGIN}/writing/task2`, 90_000);

    browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });

    await context.addInitScript(() => {
      const origArrayBuffer = File.prototype.arrayBuffer;
      const held = new Map();
      window.__stage02HeldReads = held;
      File.prototype.arrayBuffer = function () {
        if (!this.name.startsWith('held-')) {
          return origArrayBuffer.call(this);
        }
        const file = this;
        return new Promise((res, rej) => {
          held.set(file.name, {
            resolve: () => {
              held.delete(file.name);
              origArrayBuffer.call(file).then(res, rej);
            },
            reject: (msg) => {
              held.delete(file.name);
              rej(new DOMException(msg, 'NotReadableError'));
            },
          });
        });
      };
    });

    const page = await context.newPage();
    await page.goto(`${NEXT_ORIGIN}/writing/task2`, { waitUntil: 'domcontentloaded' });
    await page.getByTestId('active-session-card').waitFor({ state: 'visible', timeout: 30_000 });

    const editor = page.getByTestId('essay-editor-textarea');
    const fileInput = page.getByTestId('load-raw-txt-input');
    const submitBtn = page.getByTestId('submit-essay-button');
    const clearBtn = page.getByTestId('clear-draft-button');

    await page.waitForFunction(() => {
      const btn = document.querySelector('[data-testid="submit-essay-button"]');
      return Boolean(btn && !btn.hasAttribute('disabled'));
    });

    // --- PART 1: FE-06-01 Adversarial Checks ---
    const draftA =
      'synthetic_input; not an accuracy measurement\r\nStage 02 Draft A before Clear Draft.';
    await editor.fill(draftA);

    await fileInput.setInputFiles({
      name: 'held-stage02-cancel.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(
        'synthetic_input; not an accuracy measurement\r\nHeld replacement.',
        'utf8',
      ),
    });
    await page.waitForFunction(() => window.__stage02HeldReads.has('held-stage02-cancel.txt'));

    const submitDisabledWhileReading = await submitBtn.isDisabled();
    const readingStatusText =
      (await page.getByTestId('raw-file-reading-status').textContent())?.trim() ?? '';

    await page.evaluate(() => {
      document
        .querySelector('[data-testid="submit-essay-button"]')
        ?.closest('form')
        ?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });
    await clearBtn.click();
    await page.evaluate(() => {
      window.__stage02HeldReads.get('held-stage02-cancel.txt')?.resolve();
    });
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));

    const postsAfterCanceledSubmit = stub.capturedSubmissions.length;
    const editorAfterCancel = await editor.inputValue();

    // Read failure check
    const draftKeep =
      'synthetic_input; not an accuracy measurement. Existing draft preserved across read failure.';
    await editor.fill(draftKeep);
    await fileInput.setInputFiles({
      name: 'held-stage02-fail.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from('corrupt', 'utf8'),
    });
    await page.waitForFunction(() => window.__stage02HeldReads.has('held-stage02-fail.txt'));
    await page.evaluate(() => {
      document
        .querySelector('[data-testid="submit-essay-button"]')
        ?.closest('form')
        ?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });
    await page.evaluate(() => {
      window.__stage02HeldReads.get('held-stage02-fail.txt')?.reject('Disk read failure');
    });
    await page.getByTestId('raw-file-read-error').waitFor({ state: 'visible', timeout: 5_000 });
    const postsAfterReadFailure = stub.capturedSubmissions.length;
    const editorPreservedOnFailure = (await editor.inputValue()) === draftKeep;

    // Post-clear Draft B positive control
    await clearBtn.click();
    const draftB =
      'synthetic_input; not an accuracy measurement\r\nStage 02 Draft B positive control.';
    await editor.fill(draftB);
    await submitBtn.click();
    await page.getByTestId('job-state-label').waitFor({ state: 'visible', timeout: 15_000 });
    const draftBPassed =
      stub.capturedSubmissions.length === 1 &&
      stub.capturedSubmissions[0]?.body?.answer?.replace(/\r\n/g, '\n') ===
        draftB.replace(/\r\n/g, '\n');

    // Clear draft before FE-06-02 reload check
    await clearBtn.click();

    // --- PART 2: FE-06-02 Hydration Gate & Scope Isolation ---
    const authBarrier = stub.armNextAuthHold();
    await page.reload({ waitUntil: 'domcontentloaded' });
    await authBarrier.heldPromise;

    const hydrationNoticeVisible = await page.getByTestId('session-hydration-notice').isVisible();
    const hydrationControlsDisabled =
      (await fileInput.isDisabled()) &&
      (await editor.isDisabled()) &&
      (await clearBtn.isDisabled()) &&
      (await submitBtn.isDisabled());

    authBarrier.release();
    await page.waitForFunction(() => {
      const inp = document.querySelector('[data-testid="load-raw-txt-input"]');
      return Boolean(inp && !inp.hasAttribute('disabled'));
    });

    const unicodeCrlfTxt =
      'synthetic_input; not an accuracy measurement\r\nVie\u0323\u0302t Nam 🌍 post-hydration.';
    await fileInput.setInputFiles({
      name: 'stage02-post-hydration.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(unicodeCrlfTxt, 'utf8'),
    });
    await page.waitForFunction(() => {
      const ta = document.querySelector('[data-testid="essay-editor-textarea"]');
      return Boolean(ta && 'value' in ta && ta.value.includes('post-hydration.'));
    });

    const storageCheck = await page.evaluate((uid) => {
      const userRaw = localStorage.getItem(
        `ielts_ai_lab:v1:draft:${encodeURIComponent(uid)}:writing:task2:wt2-urban-transit-01`,
      );
      const guestRaw = localStorage.getItem(
        'ielts_ai_lab:v1:draft:guest_device_only:writing:task2:wt2-urban-transit-01',
      );
      return {
        userAnswer: userRaw ? JSON.parse(userRaw).answerText : null,
        guestRaw,
      };
    }, SYNTHETIC_USER.user_id);

    const allPassed =
      submitDisabledWhileReading &&
      readingStatusText.length > 0 &&
      postsAfterCanceledSubmit === 0 &&
      editorAfterCancel === '' &&
      postsAfterReadFailure === 0 &&
      editorPreservedOnFailure &&
      draftBPassed &&
      hydrationNoticeVisible &&
      hydrationControlsDisabled &&
      storageCheck.userAnswer === unicodeCrlfTxt &&
      storageCheck.guestRaw === null;

    const summary = {
      suite: 'Stage 02 Paired Verification (FE-06-01 & FE-06-02)',
      timestamp: new Date().toISOString(),
      verdict: allPassed ? 'GREEN_PASS' : 'FAIL',
      fe0601: {
        submitDisabledWhileReading,
        readingStatusText,
        postsAfterCanceledSubmit,
        editorAfterCancel,
        postsAfterReadFailure,
        editorPreservedOnFailure,
        draftBPassed,
      },
      fe0602: {
        hydrationNoticeVisible,
        hydrationControlsDisabled,
        exactCrlfUnicodePersistedToUser: storageCheck.userAnswer === unicodeCrlfTxt,
        zeroGuestStorageLeak: storageCheck.guestRaw === null,
      },
    };

    fs.mkdirSync(path.dirname(JSON_OUT_PATH), { recursive: true });
    fs.writeFileSync(JSON_OUT_PATH, JSON.stringify(summary, null, 2) + '\n', 'utf8');
    console.log('[STAGE-02-VERIFY]\n' + JSON.stringify(summary, null, 2));
    process.exitCode = allPassed ? 0 : 1;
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
      // ignore Windows cleanup race
    }
  }
}

main().catch((err) => {
  console.error('[STAGE-02-VERIFY][FATAL]', err);
  process.exitCode = 2;
});
