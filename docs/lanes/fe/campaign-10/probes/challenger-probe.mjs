#!/usr/bin/env node
/**
 * Stage 02 Independent Adversarial Challenger Probe (`@boost-challenger`)
 *
 * Read-only against `fe/` and `be/` source & repo tests.
 * Uses `NEXT_DIST_DIR=.next-pw-fixture` (already present in `fe/apps/web/tsconfig.json`
 * and ignored by `.gitignore`) so Next.js 15 never mutates `tsconfig.json`, and removes
 * `.next-pw-fixture` + kills its own spawned process tree on exit.
 *
 * All synthetic payloads carry `synthetic_input; not an accuracy measurement`.
 * Zero cloud API keys, zero external network probes.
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

const requireFromWeb = createRequire(path.join(WEB_DIR, 'package.json'));
const { chromium } = requireFromWeb('@playwright/test');

const STUB_PORT = Number(process.env.CHALLENGER_STUB_PORT || 3236);
const NEXT_PORT = Number(process.env.CHALLENGER_NEXT_PORT || 3237);
const STUB_ORIGIN = `http://127.0.0.1:${STUB_PORT}`;
const NEXT_ORIGIN = `http://127.0.0.1:${NEXT_PORT}`;
const JSON_OUT_PATH = path.join(__dirname, 'challenger-probe.json');

const USER_A = {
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

function startAdversarialStubServer(port) {
  const capturedSubmissions = [];
  const capturedAssessments = [];
  let authMode = 'userA'; // 'userA' | 'unauth_401' | 'error_503' | 'socket_reset'
  let sessionSeq = 1;

  let holdAuthMe = false;
  let authHeldResolve = null;
  let authGateResolve = null;
  let activeAuthBarrier = null;

  let holdNextSubmissionPost = false;
  let subHeldResolve = null;
  let subGateResolve = null;
  let activeSubBarrier = null;

  function armAuthHold() {
    holdAuthMe = true;
    const heldPromise = new Promise((res) => {
      authHeldResolve = res;
    });
    const gatePromise = new Promise((res) => {
      authGateResolve = res;
    });
    activeAuthBarrier = {
      heldPromise,
      gatePromise,
      release: () => {
        holdAuthMe = false;
        const fn = authGateResolve;
        authGateResolve = null;
        fn?.();
      },
    };
    return activeAuthBarrier;
  }

  function armSubmissionPostHold() {
    holdNextSubmissionPost = true;
    const heldPromise = new Promise((res) => {
      subHeldResolve = res;
    });
    const gatePromise = new Promise((res) => {
      subGateResolve = res;
    });
    activeSubBarrier = {
      heldPromise,
      gatePromise,
      release: () => {
        holdNextSubmissionPost = false;
        const fn = subGateResolve;
        subGateResolve = null;
        fn?.();
      },
    };
    return activeSubBarrier;
  }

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
            reason: 'Challenger stub ready for Writing Task 2.',
            modes: ['daily', 'advanced'],
          },
          {
            id: 'writing.task1.scoring',
            skill: 'writing',
            task: 'task1',
            status: 'unavailable',
            reason: 'Task 1 live scoring gated in sw-api-v1.',
            modes: ['daily', 'advanced'],
          },
        ],
        providers: [
          {
            provider_id: 'deterministic-synthetic-stub',
            modality: 'text',
            status: 'experimental',
            reason: 'Synthetic local stub',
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
      if (authMode === 'socket_reset') {
        req.socket.destroy();
        return;
      }
      if (authMode === 'error_503') {
        return sendJson(503, {
          error: {
            code: 'service_unavailable',
            message: 'Auth store temporarily unavailable',
            retryable: true,
            request_id: 'req_challenger_503',
          },
        });
      }
      if (authMode === 'unauth_401') {
        return sendJson(401, {
          error: {
            code: 'unauthenticated',
            message: 'No active invitation session',
            retryable: false,
            request_id: 'req_challenger_401',
          },
        });
      }
      return sendJson(200, {
        user: USER_A,
        csrf_token: `csrf_challenger_${sessionSeq}`,
        expires_at: '2099-12-31T23:59:59Z',
      });
    }

    if (req.method === 'GET' && url.pathname === '/api/v1/auth/csrf') {
      return sendJson(200, { csrf_token: `csrf_challenger_${sessionSeq}` });
    }

    if (req.method === 'POST' && url.pathname === '/api/v1/auth/logout') {
      authMode = 'unauth_401';
      return sendJson(200, { status: 'logged_out' });
    }

    if (req.method === 'POST' && url.pathname === '/api/v1/auth/login') {
      await readJsonBody(req);
      sessionSeq += 1;
      authMode = 'userA';
      return sendJson(200, {
        user: USER_A,
        csrf_token: `csrf_challenger_${sessionSeq}`,
        expires_at: '2099-12-31T23:59:59Z',
      });
    }

    if (req.method === 'POST' && url.pathname === '/api/v1/submissions') {
      const body = await readJsonBody(req);
      const seq = capturedSubmissions.length + 1;
      const submissionId = `01939b10-4a00-7000-8000-${String(seq).padStart(12, '0')}`;
      capturedSubmissions.push({
        seq,
        submissionId,
        idempotencyKey: req.headers['idempotency-key'] || null,
        csrfToken: req.headers['x-csrf-token'] || null,
        body,
      });
      if (holdNextSubmissionPost && activeSubBarrier) {
        const notify = subHeldResolve;
        subHeldResolve = null;
        notify?.({ seq, submissionId });
        await activeSubBarrier.gatePromise;
      }
      return sendJson(201, { submission_id: submissionId });
    }

    if (req.method === 'POST' && url.pathname === '/api/v1/assessments') {
      const body = await readJsonBody(req);
      const seq = capturedAssessments.length + 1;
      const assessmentId = `01939b10-4b00-7000-8000-${String(seq).padStart(12, '0')}`;
      const jobId = `01939b10-4c00-7000-8000-${String(seq).padStart(12, '0')}`;
      capturedAssessments.push({
        seq,
        assessmentId,
        jobId,
        submissionId: body?.submission_id ?? null,
      });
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

    if (req.method === 'GET' && url.pathname === '/api/v1/admin/providers') {
      return sendJson(403, {
        error: {
          code: 'forbidden',
          message: 'Learner is not admin',
          retryable: false,
          request_id: 'req_adm_403',
        },
      });
    }

    return sendJson(404, {
      error: {
        code: 'not_found',
        message: `Unhandled route ${req.method} ${url.pathname}`,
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
        setAuthMode: (nextMode) => {
          authMode = nextMode;
        },
        armAuthHold,
        armSubmissionPostHold,
        close: () =>
          new Promise((resClose) => {
            activeAuthBarrier?.release();
            activeSubBarrier?.release();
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
      // already exited
    }
  }
}

async function settleFrames(page) {
  await page.evaluate(
    () =>
      new Promise((r) =>
        requestAnimationFrame(() => requestAnimationFrame(r)),
      ),
  );
}

async function main() {
  // `.next-pw-fixture` is already listed in fe/apps/web/tsconfig.json include,
  // so Next.js 15 will never mutate tsconfig.json on startup.
  const distDirName = '.next-pw-fixture';
  const distDirPath = path.join(WEB_DIR, distDirName);

  let stub = null;
  let nextProc = null;
  let browser = null;
  const pageErrors = [];
  const results = {};

  try {
    stub = await startAdversarialStubServer(STUB_PORT);
    fs.rmSync(distDirPath, { recursive: true, force: true });

    nextProc = spawn(
      process.execPath,
      [
        './node_modules/next/dist/bin/next',
        'dev',
        '-H',
        '127.0.0.1',
        '-p',
        String(NEXT_PORT),
      ],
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
    const context = await browser.newContext({
      viewport: { width: 1440, height: 900 },
    });

    await context.addInitScript(() => {
      const origArrayBuffer = File.prototype.arrayBuffer;
      const held = new Map();
      window.__challengerHeldFiles = held;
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
              rej(new DOMException(msg || 'Unreadable file', 'NotReadableError'));
            },
          });
        });
      };
    });

    const page = await context.newPage();
    page.on('pageerror', (err) => {
      pageErrors.push(err.message || String(err));
    });

    await page.goto(`${NEXT_ORIGIN}/writing`, { waitUntil: 'domcontentloaded' });
    await page.getByTestId('active-session-card').waitFor({ state: 'visible', timeout: 30_000 });

    const editor = page.getByTestId('essay-editor-textarea');
    const fileInput = page.getByTestId('load-raw-txt-input');
    const submitBtn = page.getByTestId('submit-essay-button');
    const clearBtn = page.getByTestId('clear-draft-button');

    await page.waitForFunction(() => {
      const btn = document.querySelector('[data-testid="submit-essay-button"]');
      return Boolean(btn && !btn.hasAttribute('disabled'));
    });

    // =========================================================================
    // C1-A: Native HTMLFormElement.requestSubmit() (no submitter) while .txt read
    //       is held -> Clear Draft -> Release read => 0 POSTs, empty after reload
    // =========================================================================
    const draftA1 =
      'synthetic_input; not an accuracy measurement\r\nChallenger Draft A1 before requestSubmit + Clear.';
    await editor.fill(draftA1);
    await fileInput.setInputFiles({
      name: 'held-c1a.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(
        'synthetic_input; not an accuracy measurement\r\nHeld C1A replacement.',
        'utf8',
      ),
    });
    await page.waitForFunction(() => window.__challengerHeldFiles.has('held-c1a.txt'));

    const c1aReadingCheck = await page.evaluate(() => {
      const sub = document.querySelector('[data-testid="submit-essay-button"]');
      const inp = document.querySelector('[data-testid="load-raw-txt-input"]');
      const status = document.querySelector('[data-testid="raw-file-reading-status"]');
      const subDesc = (sub?.getAttribute('aria-describedby') || '').split(/\s+/);
      const inpDesc = (inp?.getAttribute('aria-describedby') || '').split(/\s+/);
      // Native form.requestSubmit() WITHOUT submitter bypasses disabled <button type="submit">!
      const form = sub?.closest('form');
      form?.requestSubmit();
      return {
        submitDisabled: Boolean(sub?.hasAttribute('disabled')),
        statusVisible: Boolean(status && status.textContent?.trim()),
        linkedToSubmit: Boolean(status?.id && subDesc.includes(status.id)),
        linkedToFileInput: Boolean(status?.id && inpDesc.includes(status.id)),
      };
    });

    await clearBtn.click();
    await page.evaluate(() => window.__challengerHeldFiles.get('held-c1a.txt')?.resolve());
    await settleFrames(page);

    const postsAfterC1A = stub.capturedSubmissions.length;
    const editorAfterC1A = await editor.inputValue();

    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => {
      const btn = document.querySelector('[data-testid="submit-essay-button"]');
      return Boolean(btn && !btn.hasAttribute('disabled'));
    });
    const editorAfterC1AReload = await editor.inputValue();
    results.C1_A_requestSubmit_then_clear = {
      passed:
        c1aReadingCheck.submitDisabled &&
        c1aReadingCheck.statusVisible &&
        c1aReadingCheck.linkedToSubmit &&
        c1aReadingCheck.linkedToFileInput &&
        postsAfterC1A === 0 &&
        stub.capturedSubmissions.length === 0 &&
        editorAfterC1A === '' &&
        editorAfterC1AReload === '',
      details: {
        ...c1aReadingCheck,
        postsAfterC1A,
        editorAfterC1A,
        editorAfterC1AReload,
      },
    };

    // =========================================================================
    // C1-B: Enter key on radio control while .txt read is held + Clear Draft
    // =========================================================================
    await editor.fill(
      'synthetic_input; not an accuracy measurement\r\nChallenger Draft A2 before Enter key.',
    );
    await fileInput.setInputFiles({
      name: 'held-c1b.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(
        'synthetic_input; not an accuracy measurement\r\nHeld C1B replacement.',
        'utf8',
      ),
    });
    await page.waitForFunction(() => window.__challengerHeldFiles.has('held-c1b.txt'));

    await page.getByTestId('mode-radio-daily').focus();
    await page.keyboard.press('Enter');
    await clearBtn.click();
    await page.evaluate(() => window.__challengerHeldFiles.get('held-c1b.txt')?.resolve());
    await settleFrames(page);

    results.C1_B_enter_key_during_file_read = {
      passed:
        stub.capturedSubmissions.length === 0 && (await editor.inputValue()) === '',
      postsCount: stub.capturedSubmissions.length,
    };

    // =========================================================================
    // C1-C: Submit clicked BEFORE file selection (in-flight POST held) ->
    //       user selects new .txt file mid-POST -> 0 assessments for stale POST,
    //       new .txt preserved without auto-submitting!
    // =========================================================================
    const subHold = stub.armSubmissionPostHold();
    await editor.fill(
      'synthetic_input; not an accuracy measurement\r\nChallenger Draft A3 sent before file select.',
    );
    await submitBtn.click();
    await subHold.heldPromise;

    const midPostReplacementTxt =
      'synthetic_input; not an accuracy measurement\r\nReplacement .txt selected while POST A3 was in flight.';
    await fileInput.setInputFiles({
      name: 'mid-post-replacement.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(midPostReplacementTxt, 'utf8'),
    });
    await page.waitForFunction(() => {
      const ta = document.querySelector('[data-testid="essay-editor-textarea"]');
      return Boolean(ta && 'value' in ta && ta.value.includes('while POST A3 was in flight'));
    });

    // Release POST A3 201 response -> must NOT call POST /api/v1/assessments or auto-submit replacement!
    subHold.release();
    await settleFrames(page);
    await new Promise((r) => setTimeout(r, 150));

    results.C1_C_submit_before_file_then_select_file_mid_post = {
      passed:
        stub.capturedSubmissions.length === 1 &&
        stub.capturedAssessments.length === 0 &&
        (await editor.inputValue()) === midPostReplacementTxt.replace(/\r\n/g, '\n'),
      submissionsCount: stub.capturedSubmissions.length,
      assessmentsCount: stub.capturedAssessments.length,
    };
    await clearBtn.click();

    // =========================================================================
    // C1-D: file.arrayBuffer() rejects after Draft A4 typed + requestSubmit() pending
    //       -> Draft A4 survives intact, 0 new POSTs, alert shown!
    // =========================================================================
    const postsBeforeC1D = stub.capturedSubmissions.length;
    const draftA4 =
      'synthetic_input; not an accuracy measurement\r\nDraft A4 must survive arrayBuffer rejection.';
    await editor.fill(draftA4);
    await fileInput.setInputFiles({
      name: 'held-c1d-fail.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from('corrupt', 'utf8'),
    });
    await page.waitForFunction(() => window.__challengerHeldFiles.has('held-c1d-fail.txt'));
    await page.evaluate(() => {
      document
        .querySelector('[data-testid="submit-essay-button"]')
        ?.closest('form')
        ?.requestSubmit();
    });
    await page.evaluate(() =>
      window.__challengerHeldFiles.get('held-c1d-fail.txt')?.reject('Simulated read error'),
    );
    await page.getByTestId('raw-file-read-error').waitFor({ state: 'visible', timeout: 5_000 });
    await settleFrames(page);

    const storedA4 = await page.evaluate((uid) => {
      const raw = localStorage.getItem(
        `ielts_ai_lab:v1:draft:${encodeURIComponent(uid)}:writing:task2:wt2-urban-transit-01`,
      );
      return raw ? JSON.parse(raw).answerText : null;
    }, USER_A.user_id);

    results.C1_D_arrayBuffer_rejects_preserves_draftA = {
      passed:
        stub.capturedSubmissions.length === postsBeforeC1D &&
        (await editor.inputValue()) === draftA4.replace(/\r\n/g, '\n') &&
        storedA4 === draftA4.replace(/\r\n/g, '\n') &&
        (await fileInput.getAttribute('aria-invalid')) === 'true',
      newPosts: stub.capturedSubmissions.length - postsBeforeC1D,
      editorSurvived: (await editor.inputValue()) === draftA4.replace(/\r\n/g, '\n'),
    };
    await clearBtn.click();

    // =========================================================================
    // C1-E: Switch Prompt (/writing/task2), Switch Module, AND Switch Task (/writing)
    //       instead of Clear Draft while file read + requestSubmit() is pending
    //       => 0 POSTs, 0 cross-scope leak
    // =========================================================================
    const postsBeforeC1E = stub.capturedSubmissions.length;

    // (1) Switch prompt-select on /writing/task2
    await page.goto(`${NEXT_ORIGIN}/writing/task2`, { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => {
      const btn = document.querySelector('[data-testid="submit-essay-button"]');
      return Boolean(btn && !btn.hasAttribute('disabled'));
    });
    await editor.fill(
      'synthetic_input; not an accuracy measurement\r\nPrompt 1 draft before prompt switch.',
    );
    await fileInput.setInputFiles({
      name: 'held-c1e-prompt.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(
        'synthetic_input; not an accuracy measurement\r\nHeld prompt-switch file.',
        'utf8',
      ),
    });
    await page.waitForFunction(() => window.__challengerHeldFiles.has('held-c1e-prompt.txt'));
    await page.evaluate(() => {
      document
        .querySelector('[data-testid="submit-essay-button"]')
        ?.closest('form')
        ?.requestSubmit();
    });

    const promptSelect = page.getByTestId('prompt-select');
    await promptSelect.selectOption('wt2-remote-work-02');
    await page.evaluate(() => window.__challengerHeldFiles.get('held-c1e-prompt.txt')?.resolve());
    await settleFrames(page);
    const prompt2EditorVal = await editor.inputValue();

    // (2) Switch Module (Academic -> General) AND Task (Task 2 -> Task 1) on /writing
    await page.goto(`${NEXT_ORIGIN}/writing`, { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => {
      const btn = document.querySelector('[data-testid="submit-essay-button"]');
      return Boolean(btn && !btn.hasAttribute('disabled'));
    });
    await clearBtn.click();
    await editor.fill(
      'synthetic_input; not an accuracy measurement\r\nAcademic draft before module switch.',
    );
    await fileInput.setInputFiles({
      name: 'held-c1e-module.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(
        'synthetic_input; not an accuracy measurement\r\nHeld module-switch file.',
        'utf8',
      ),
    });
    await page.waitForFunction(() => window.__challengerHeldFiles.has('held-c1e-module.txt'));
    await page.evaluate(() => {
      document
        .querySelector('[data-testid="submit-essay-button"]')
        ?.closest('form')
        ?.requestSubmit();
    });
    await page.locator('input[name="writing_module"][value="general"]').check();
    await page.evaluate(() => window.__challengerHeldFiles.get('held-c1e-module.txt')?.resolve());
    await settleFrames(page);
    const generalModuleEditorVal = await editor.inputValue();
    await page.locator('input[name="writing_module"][value="academic"]').check();
    await clearBtn.click();

    await editor.fill(
      'synthetic_input; not an accuracy measurement\r\nTask 2 draft before task switch.',
    );
    await fileInput.setInputFiles({
      name: 'held-c1e-task.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(
        'synthetic_input; not an accuracy measurement\r\nHeld task-switch file.',
        'utf8',
      ),
    });
    await page.waitForFunction(() => window.__challengerHeldFiles.has('held-c1e-task.txt'));
    await page.evaluate(() => {
      document
        .querySelector('[data-testid="submit-essay-button"]')
        ?.closest('form')
        ?.requestSubmit();
    });
    await page.getByTestId('radio-task1').check();
    await page.evaluate(() => window.__challengerHeldFiles.get('held-c1e-task.txt')?.resolve());
    await settleFrames(page);
    const task1EditorVal = await editor.inputValue();

    await page.getByTestId('radio-task2').check();
    await clearBtn.click();

    results.C1_E_prompt_module_and_task_switch_cancel_pending_submit = {
      passed:
        stub.capturedSubmissions.length === postsBeforeC1E &&
        prompt2EditorVal === '' &&
        generalModuleEditorVal === '' &&
        task1EditorVal === '',
      newPosts: stub.capturedSubmissions.length - postsBeforeC1E,
      prompt2EditorVal,
      generalModuleEditorVal,
      task1EditorVal,
    };

    // =========================================================================
    // C1-F: Logout instead of Clear Draft while file read + requestSubmit pending
    // =========================================================================
    const postsBeforeC1F = stub.capturedSubmissions.length;
    await editor.fill(
      'synthetic_input; not an accuracy measurement\r\nDraft before logout mid-read.',
    );
    await fileInput.setInputFiles({
      name: 'held-c1f-logout.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(
        'synthetic_input; not an accuracy measurement\r\nHeld logout file.',
        'utf8',
      ),
    });
    await page.waitForFunction(() => window.__challengerHeldFiles.has('held-c1f-logout.txt'));
    await page.evaluate(() => {
      document
        .querySelector('[data-testid="submit-essay-button"]')
        ?.closest('form')
        ?.requestSubmit();
    });
    await page.getByTestId('logout-button').click();
    await page.getByTestId('guest-session-card').waitFor({ state: 'visible', timeout: 15_000 });
    await page.evaluate(() => window.__challengerHeldFiles.get('held-c1f-logout.txt')?.resolve());
    await settleFrames(page);

    results.C1_F_logout_cancels_pending_read_and_submit = {
      passed:
        stub.capturedSubmissions.length === postsBeforeC1F &&
        (await editor.inputValue()) === '',
      newPosts: stub.capturedSubmissions.length - postsBeforeC1F,
    };

    // =========================================================================
    // C1-G: Re-login User A -> valid .txt upload submits exact CRLF+Unicode,
    //       then Clear -> Draft B submits once with fresh payload & rotated key
    // =========================================================================
    await page.locator('nav a[href="/"]').first().click();
    await page.getByTestId('login-email-input').fill(USER_A.email);
    await page.getByTestId('login-password-input').fill('InviteOnly-Demo-Pass-2026!');
    await page.getByTestId('login-submit-button').click();
    await page.getByTestId('active-session-card').waitFor({ state: 'visible', timeout: 15_000 });

    await page.locator('nav a[href="/writing"]').first().click();
    await page.waitForFunction(() => {
      const btn = document.querySelector('[data-testid="submit-essay-button"]');
      return Boolean(btn && !btn.hasAttribute('disabled'));
    });

    const postsBeforeC1G = stub.capturedSubmissions.length;
    const validTxtCrlf =
      'synthetic_input; not an accuracy measurement\r\nVie\u0323\u0302t Nam 🌍 valid C1G upload.';
    await fileInput.setInputFiles({
      name: 'valid-c1g.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(validTxtCrlf, 'utf8'),
    });
    await page.waitForFunction(() => {
      const ta = document.querySelector('[data-testid="essay-editor-textarea"]');
      return Boolean(ta && 'value' in ta && ta.value.includes('valid C1G upload.'));
    });
    await submitBtn.click();
    await page.getByTestId('job-state-label').waitFor({ state: 'visible', timeout: 15_000 });

    await clearBtn.click();
    const draftB =
      'synthetic_input; not an accuracy measurement. Clean Draft B after Clear Draft.';
    await editor.fill(draftB);
    await submitBtn.click();
    await page.waitForFunction(
      (expectedLen) => true,
      postsBeforeC1G + 2,
    );
    const deadlineG = Date.now() + 10_000;
    while (stub.capturedSubmissions.length < postsBeforeC1G + 2 && Date.now() < deadlineG) {
      await new Promise((r) => setTimeout(r, 50));
    }
    const post1 = stub.capturedSubmissions[postsBeforeC1G];
    const post2 = stub.capturedSubmissions[postsBeforeC1G + 1];

    results.C1_G_positive_controls = {
      passed:
        stub.capturedSubmissions.length === postsBeforeC1G + 2 &&
        post1?.body?.answer === validTxtCrlf &&
        post2?.body?.answer === draftB &&
        Boolean(post1?.idempotencyKey) &&
        Boolean(post2?.idempotencyKey) &&
        post1?.idempotencyKey !== post2?.idempotencyKey,
    };
    await clearBtn.click();

    // =========================================================================
    // C2-A: Delayed /api/v1/auth/me on /writing -> ALL mutable inputs disabled,
    //       bilingual VI/EN message + aria-describedby, handler guards reject bypass
    // =========================================================================
    const authHold = stub.armAuthHold();
    await page.reload({ waitUntil: 'domcontentloaded' });
    await authHold.heldPromise;

    const postsBeforeC2ABypass = stub.capturedSubmissions.length;
    const c2aAuditVi = await page.evaluate(() => {
      const notice = document.querySelector('[data-testid="session-hydration-notice"]');
      const mutableControls = Array.from(
        document.querySelectorAll(
          'form input, form textarea, form select, form button[type="submit"], [data-testid="clear-draft-button"]',
        ),
      );
      const unlockedMutable = mutableControls
        .filter((el) => !el.hasAttribute('disabled'))
        .map((el) => el.getAttribute('data-testid') || el.getAttribute('name') || el.tagName);

      // Attempt adversarial handler bypasses while hydrating
      const inp = document.querySelector('[data-testid="load-raw-txt-input"]');
      if (inp instanceof HTMLInputElement) {
        const dt = new DataTransfer();
        dt.items.add(
          new File(
            ['synthetic_input; not an accuracy measurement\r\nBypass hydration'],
            'bypass.txt',
            { type: 'text/plain' },
          ),
        );
        inp.files = dt.files;
        inp.dispatchEvent(new Event('change', { bubbles: true }));
      }
      const form = document.querySelector('form');
      form?.requestSubmit();

      return {
        noticeRole: notice?.getAttribute('role'),
        noticeTextVi: notice?.textContent?.trim() || '',
        totalMutableControls: mutableControls.length,
        unlockedMutable,
      };
    });

    await page.getByTestId('locale-select').selectOption('en');
    const noticeTextEn =
      (await page.getByTestId('session-hydration-notice').textContent())?.trim() ?? '';
    await page.getByTestId('locale-select').selectOption('vi');

    authHold.release();
    await page.waitForFunction(() => {
      const inp = document.querySelector('[data-testid="load-raw-txt-input"]');
      return Boolean(inp && !inp.hasAttribute('disabled'));
    });

    const guestLeakAfterC2A = await page.evaluate(() => {
      const keys = [];
      for (let i = 0; i < localStorage.length; i++) {
        const k = localStorage.key(i);
        if (k && (k.includes('guest_device_only') || k.includes('__guest__')) && k.includes(':draft:')) {
          keys.push(k);
        }
      }
      return keys;
    });

    results.C2_A_all_mutable_inputs_disabled_bilingual = {
      passed:
        c2aAuditVi.noticeRole === 'status' &&
        c2aAuditVi.noticeTextVi.includes('Đang khôi phục phiên làm việc') &&
        noticeTextEn.includes('Restoring session') &&
        c2aAuditVi.totalMutableControls >= 11 &&
        c2aAuditVi.unlockedMutable.length === 0 &&
        stub.capturedSubmissions.length === postsBeforeC2ABypass &&
        (await editor.inputValue()) === '' &&
        guestLeakAfterC2A.length === 0,
      details: {
        ...c2aAuditVi,
        noticeTextEn,
        guestLeakAfterC2A,
      },
    };

    // =========================================================================
    // C2-B: /api/v1/auth/me fails with 401, 503, AND TCP socket reset ->
    //       UI unlocks cleanly into fail-closed guest mode in all 3 cases
    // =========================================================================
    const failureModes = ['unauth_401', 'error_503', 'socket_reset'];
    const c2bOutcomes = {};
    for (const modeName of failureModes) {
      stub.setAuthMode(modeName);
      await page.goto(`${NEXT_ORIGIN}/writing/task2`, { waitUntil: 'domcontentloaded' });
      await page.waitForFunction(
        () => {
          const inp = document.querySelector('[data-testid="load-raw-txt-input"]');
          const ta = document.querySelector('[data-testid="essay-editor-textarea"]');
          const notice = document.querySelector('[data-testid="session-hydration-notice"]');
          return Boolean(
            !notice &&
              inp &&
              !inp.hasAttribute('disabled') &&
              ta &&
              !ta.hasAttribute('disabled'),
          );
        },
        undefined,
        { timeout: 15_000 },
      );
      const consentChecked = await page
        .getByTestId('cloud-consent-checkbox')
        .isChecked();
      const guestCardVisible = await page
        .getByTestId('guest-session-card')
        .isVisible();
      c2bOutcomes[modeName] = {
        unlockedCleanly: true,
        consentFailClosed: consentChecked === false,
        guestCardVisible,
      };
    }
    results.C2_B_auth_me_failures_unlock_cleanly = {
      passed: failureModes.every(
        (m) =>
          c2bOutcomes[m]?.unlockedCleanly &&
          c2bOutcomes[m]?.consentFailClosed &&
          c2bOutcomes[m]?.guestCardVisible,
      ),
      outcomes: c2bOutcomes,
    };

    // =========================================================================
    // C2-C: Same userId, new authEpoch mid-read isolation:
    //       (1) Single-tab logout + re-login as SAME USER_A
    //       (2) Cross-tab BroadcastChannel logout + re-login as SAME USER_A
    //           WITHOUT unmounting Tab 1 WritingDesk!
    // =========================================================================
    await page.goto(`${NEXT_ORIGIN}/`, { waitUntil: 'domcontentloaded' });
    await page.getByTestId('login-email-input').fill(USER_A.email);
    await page.getByTestId('login-password-input').fill('InviteOnly-Demo-Pass-2026!');
    await page.getByTestId('login-submit-button').click();
    await page.getByTestId('active-session-card').waitFor({ state: 'visible', timeout: 15_000 });

    // (1) Single-tab same-userId new-authEpoch
    await page.locator('nav a[href="/writing/task2"]').first().click();
    await page.waitForFunction(() => {
      const inp = document.querySelector('[data-testid="load-raw-txt-input"]');
      return Boolean(inp && !inp.hasAttribute('disabled'));
    });

    await fileInput.setInputFiles({
      name: 'held-c2c-single-tab.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(
        'synthetic_input; not an accuracy measurement\r\nStale old-epoch User A upload (single tab).',
        'utf8',
      ),
    });
    await page.waitForFunction(() =>
      window.__challengerHeldFiles.has('held-c2c-single-tab.txt'),
    );

    await page.getByTestId('logout-button').click();
    await page.getByTestId('guest-session-card').waitFor({ state: 'visible', timeout: 15_000 });
    await page.locator('nav a[href="/"]').first().click();
    await page.getByTestId('login-email-input').fill(USER_A.email);
    await page.getByTestId('login-password-input').fill('InviteOnly-Demo-Pass-2026!');
    await page.getByTestId('login-submit-button').click();
    await page.getByTestId('active-session-card').waitFor({ state: 'visible', timeout: 15_000 });

    await page.locator('nav a[href="/writing/task2"]').first().click();
    await page.waitForFunction(() => {
      const inp = document.querySelector('[data-testid="load-raw-txt-input"]');
      return Boolean(inp && !inp.hasAttribute('disabled'));
    });
    await page.evaluate(() =>
      window.__challengerHeldFiles.get('held-c2c-single-tab.txt')?.resolve(),
    );
    await settleFrames(page);
    const singleTabEditorAfterStaleRelease = await editor.inputValue();

    // (2) Cross-tab same-userId new-authEpoch (Tab 1 WritingDesk stays mounted!)
    const tab2 = await context.newPage();
    await tab2.goto(`${NEXT_ORIGIN}/`, { waitUntil: 'domcontentloaded' });
    await tab2.getByTestId('active-session-card').waitFor({ state: 'visible', timeout: 15_000 });

    await fileInput.setInputFiles({
      name: 'held-c2c-cross-tab.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(
        'synthetic_input; not an accuracy measurement\r\nStale old-epoch User A upload (cross tab, mounted desk).',
        'utf8',
      ),
    });
    await page.waitForFunction(() =>
      window.__challengerHeldFiles.has('held-c2c-cross-tab.txt'),
    );

    // Tab 2 logs out User A and logs back in as the EXACT SAME User A!
    await tab2.getByTestId('logout-button').click();
    await tab2.getByTestId('guest-session-card').waitFor({ state: 'visible', timeout: 15_000 });
    await tab2.getByTestId('login-email-input').fill(USER_A.email);
    await tab2.getByTestId('login-password-input').fill('InviteOnly-Demo-Pass-2026!');
    await tab2.getByTestId('login-submit-button').click();
    await tab2.getByTestId('active-session-card').waitFor({ state: 'visible', timeout: 15_000 });

    // Wait for Tab 1 BroadcastChannel auth_changed sync to settle back to User A
    await page.getByTestId('active-session-card').waitFor({ state: 'visible', timeout: 15_000 });
    await page.waitForFunction(() => {
      const inp = document.querySelector('[data-testid="load-raw-txt-input"]');
      return Boolean(inp && !inp.hasAttribute('disabled'));
    });

    // Release Tab 1's pre-relogin held file read -> MUST NOT leak into User A's new session!
    await page.evaluate(() =>
      window.__challengerHeldFiles.get('held-c2c-cross-tab.txt')?.resolve(),
    );
    await settleFrames(page);
    const crossTabEditorAfterStaleRelease = await editor.inputValue();

    // Fresh upload in Tab 1 after cross-tab re-login MUST succeed
    const freshEpochUpload =
      'synthetic_input; not an accuracy measurement\r\nFresh new-epoch User A upload.';
    await fileInput.setInputFiles({
      name: 'fresh-new-epoch.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(freshEpochUpload, 'utf8'),
    });
    await page.waitForFunction(() => {
      const ta = document.querySelector('[data-testid="essay-editor-textarea"]');
      return Boolean(ta && 'value' in ta && ta.value.includes('Fresh new-epoch User A upload.'));
    });
    const freshTab1Loaded =
      (await editor.inputValue()) === freshEpochUpload.replace(/\r\n/g, '\n');

    results.C2_C_same_userId_new_authEpoch_isolation = {
      passed:
        singleTabEditorAfterStaleRelease === '' &&
        crossTabEditorAfterStaleRelease === '' &&
        freshTab1Loaded,
      singleTabEditorAfterStaleRelease,
      crossTabEditorAfterStaleRelease,
      freshTab1Loaded,
    };

    // =========================================================================
    // C2-D: React StrictMode & runtime console/pageerror hygiene
    // =========================================================================
    results.C2_D_strict_mode_zero_page_errors = {
      passed: pageErrors.length === 0,
      pageErrors,
    };

    const allPassed = Object.values(results).every((r) => r && r.passed === true);
    const summary = {
      probe: 'challenger-probe.mjs (@boost-challenger Stage 02)',
      timestamp: new Date().toISOString(),
      verdict: allPassed ? 'ALL_CHALLENGER_PROBES_PASSED' : 'CHALLENGER_FOUND_FAILURE',
      ports: { stubPort: STUB_PORT, nextPort: NEXT_PORT },
      results,
    };

    fs.mkdirSync(path.dirname(JSON_OUT_PATH), { recursive: true });
    fs.writeFileSync(JSON_OUT_PATH, JSON.stringify(summary, null, 2) + '\n', 'utf8');
    console.log(JSON.stringify(summary, null, 2));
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
    await new Promise((r) => setTimeout(r, 400));
    try {
      fs.rmSync(distDirPath, { recursive: true, force: true });
    } catch {
      // ignore Windows lock race
    }
  }
}

main().catch((err) => {
  console.error('[CHALLENGER-PROBE][FATAL]', err);
  process.exitCode = 2;
});
