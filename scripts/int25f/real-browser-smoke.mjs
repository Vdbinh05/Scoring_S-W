/**
 * Real browser smoke for FE-24. Use a built/started frontend with the real
 * FastAPI rewrite. The only injected fault drops one accepted submission response.
 */
import fs from 'node:fs/promises';
import path from 'node:path';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const env = process.env;
for (const name of ['FE24_WEB_DIR', 'FE24_ORIGIN', 'FE24_ACCOUNTS_FILE', 'FE24_BROWSER_EVIDENCE']) {
  assert(env[name], name + ' is required');
}
const origin = new URL(env.FE24_ORIGIN);
assert.equal(origin.hostname, '127.0.0.1');
const req = createRequire(path.join(env.FE24_WEB_DIR, 'package.json'));
const { chromium, expect } = req('@playwright/test');
const accounts = JSON.parse((await fs.readFile(env.FE24_ACCOUNTS_FILE, 'utf8')).replace(/^\uFEFF/, ''));
const [primary, secondary] = accounts.ephemeral_dev_accounts;
const output = env.FE24_BROWSER_EVIDENCE;
await fs.mkdir(output, { recursive: true });

const studio = '/writing/editor?task=task2&module=academic&prompt=wt2-urban-transit-01';
const essay = '[synthetic_input; not an accuracy measurement] Compared with new highways, a reliable railway moves '
  + 'large groups of commuters while making town centres quieter. A phased investment, paired with bus transfers '
  + 'and accessible stations, can improve daily journeys. Fare integration would help people living outside the '
  + 'town centre. However, construction requires financial planning and communication with local businesses. A city '
  + 'could start with existing tracks to reduce disruption and increase frequencies as ridership grows. ';
const original = essay.repeat(3);
const revised = '[synthetic_input; not an accuracy measurement] Revised draft after an accepted response was lost. ' + original;
const browser = await chromium.launch({ headless: true, ...(env.PW_CHROMIUM_EXECUTABLE
  ? { executablePath: env.PW_CHROMIUM_EXECUTABLE } : {}) });
const journeys = [];
const health = [];
const servedBuild = new URL('/_next/static/' + env.FE24FR_BUILD_ID + '/_buildManifest.js', origin);
async function checkHealth() {
  const observations = await Promise.allSettled([
    fetch(servedBuild, { signal: AbortSignal.timeout(3000), cache: 'no-store' }),
    fetch(env.FE24FR_API_ORIGIN + '/api/v2/capabilities', {
      headers: { 'X-SW-API-Profile': 'custom-practice-v1' },
      signal: AbortSignal.timeout(3000),
    }),
  ]);
  health.push({ timestamp: new Date().toISOString(), services: observations.map(outcome =>
    outcome.status === 'fulfilled' ? outcome.value.status : outcome.reason.name) });
  await Promise.allSettled(observations.filter(result => result.status === 'fulfilled')
    .map(result => result.value.body?.cancel()));
  return health.at(-1).services.every(status => status === 200);
}
assert(await checkHealth(), 'Frontend exact build or backend capability probe failed before tests');
let healthActive = true;
let pendingHealth = Promise.resolve();
const healthTimer = setInterval(() => {
  if (!healthActive) return;
  pendingHealth = pendingHealth.then(checkHealth).catch(() => {});
}, 2500);

async function login(page, account) {
  await page.goto('/login');
  await page.getByTestId('login-email-input').fill(account.email);
  await page.getByTestId('login-password-input').fill(account.password);
  await page.locator('#auth-invite').fill(account.invitation_code);
  const completed = page.waitForResponse(r => r.url().endsWith('/api/v2/auth/login'));
  await page.getByTestId('login-submit-button').click();
  assert.equal((await completed).status(), 200);
  await page.waitForURL('**/home');
}

async function run(name, fn) {
  if (env.FE24_JOURNEYS && !env.FE24_JOURNEYS.split(',').includes(name)) return;
  const context = await browser.newContext({ baseURL: origin.href, viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();
  await page.emulateMedia({ reducedMotion: 'reduce' });
  page.setDefaultTimeout(10000);
  page.setDefaultNavigationTimeout(15000);
  const calls = [];
  const captures = [];
  const pendingResponses = [];
  context.on('response', r => {
    const url = new URL(r.url());
    if (url.pathname.startsWith('/api/')) {
      const call = { path: url.pathname, method: r.request().method(), status: r.status() };
      calls.push(call);
      if (call.status >= 400) {
        pendingResponses.push(r.json().then(body => {
          call.errorCode = body.error?.code ?? body.code;
        }).catch(() => {}));
      } else if (call.method === 'POST' && [
        '/api/v2/writing/submissions', '/api/v2/speaking/submissions', '/api/v2/assessments',
        '/api/v2/writing/composites', '/api/v2/speaking/audio-artifacts', '/api/v2/writing/visual-assets',
      ].includes(call.path)) {
        pendingResponses.push(r.json().then(body => {
          for (const key of ['submission_id', 'assessment_id', 'job_id', 'composite_id',
            'audio_artifact_id', 'visual_asset_id']) {
            if (typeof body[key] === 'string') call[key] = body[key];
          }
        }).catch(() => {}));
      }
    }
  });
  try {
    const result = await fn(page, context, captures);
    await page.screenshot({ path: path.join(output, name + '.png') });
    journeys.push({ name, status: 'PASS', requests: calls, captures, result });
  } catch (error) {
    // Exclude stack and form values. Credentials must never enter the evidence output.
    await page.screenshot({ path: path.join(output, name + '-failure.png'),
      mask: [page.locator('#auth-password'), page.locator('#auth-invite')] }).catch(() => {});
    const detail = String(error.message).split('\n')[0].slice(0, 200);
    const sanitized = [primary, secondary].reduce((value, account) =>
      value.replaceAll(account.password, '[redacted]').replaceAll(account.invitation_code, '[redacted]'), detail);
    journeys.push({ name, status: 'FAIL', detail: sanitized, requests: calls, captures });
  } finally {
    await Promise.allSettled(pendingResponses);
    await context.close();
    await fs.writeFile(path.join(output, 'real-browser-results.json'), JSON.stringify(journeys, null, 2));
    await fs.writeFile(path.join(output, 'health-ledger.json'), JSON.stringify(health, null, 2));
  }
}

await run('real-login-writing-task2-history-owner-isolation', async (page, context) => {
  await page.goto('/home');
  await expect(page.getByTestId('protected-route-auth-gate')).toBeVisible();
  await login(page, primary);
  await page.reload();
  await expect(page.getByTestId('overview-signed-in-panel')).toBeVisible();
  await page.goto(studio);
  const input = page.getByTestId('essay-editor-textarea');
  await input.fill(original);
  await expect(page.getByTestId('draft-save-status')).toContainText('Đã lưu');
  await page.reload();
  await expect(input).toHaveValue(original);
  const consent = page.getByTestId('writing-consent-text-checkbox');
  if (!(await consent.isChecked())) await consent.check();
  const submission = page.waitForResponse(r => r.url().endsWith('/api/v2/writing/submissions') &&
    r.request().method() === 'POST');
  const assessment = page.waitForResponse(r => r.url().endsWith('/api/v2/assessments') &&
    r.request().method() === 'POST');
  await page.getByTestId('submit-essay-button').click();
  const sent = await submission;
  const createdJob = await assessment;
  assert.equal(sent.status(), 201);
  assert.equal(createdJob.status(), 202);
  const submissionBody = await sent.json();
  const jobBody = await createdJob.json();
  assert.equal(submissionBody.submission_id, jobBody.submission_id);
  await page.waitForURL('**/writing/result**');
  await expect(page.getByTestId('writing-result-summary-card')).toBeVisible();
  await expect(page.getByTestId('immutable-annotated-essay')).toContainText('Compared with new highways');
  const resultPath = new URL(page.url()).pathname + new URL(page.url()).search;
  await page.goto('/writing/history');
  await expect(page.locator('main')).toContainText(/giao thông|transport|Writing|Lịch sử/i);
  await page.getByTestId('sidebar-logout-button').click();
  await page.waitForURL('**/login');
  await page.goto(resultPath);
  await expect(page.getByTestId('protected-route-auth-gate')).toBeVisible();
  await login(page, secondary);
  assert.equal((await context.request.get('/api/v2/submissions/' + jobBody.submission_id, {
    headers: { 'X-SW-API-Profile': 'custom-practice-v1' },
  })).status(), 404);
  await page.goto('/home');
  return { submissionId: jobBody.submission_id, jobId: jobBody.job_id, assessmentId: jobBody.assessment_id };
});

await run('real-write-lost-response-immutable-retry', async (page, context, captures) => {
  await login(page, primary);
  await page.goto(studio);
  const endpoint = '**/api/v2/writing/submissions';
  let firstBody;
  let firstKey;
  let acceptedId;
  let deliveryDropped = false;
  await context.route(endpoint, async route => {
    if (route.request().method() !== 'POST') return route.continue();
    const body = route.request().postData();
    const key = route.request().headers()['idempotency-key'];
    const response = await route.fetch();
    const payload = await response.json();
    captures.push({ request: 'writing-submission', backendStatus: response.status(),
      submissionId: payload.submission_id, reusedKey: !firstKey || firstKey === key,
      samePayload: !firstBody || firstBody === body });
    if (!deliveryDropped) {
      deliveryDropped = true;
      firstBody = body;
      firstKey = key;
      acceptedId = payload.submission_id;
      return route.abort('connectionreset');
    }
    return route.fulfill({ response });
  });
  const input = page.getByTestId('essay-editor-textarea');
  await input.fill(original);
  const consent = page.getByTestId('writing-consent-text-checkbox');
  if (!(await consent.isChecked())) await consent.check();
  await page.getByTestId('submit-essay-button').click();
  await expect.poll(() => captures.length).toBeGreaterThan(0);
  assert.equal(captures[0].backendStatus, 201);
  const alert = page.getByTestId('writing-submit-error-alert');
  await expect(alert).toBeVisible();
  if (await input.isEditable()) await input.fill(revised);
  const replay = page.waitForResponse(r => r.url().endsWith('/api/v2/writing/submissions') &&
    r.request().method() === 'POST');
  const retry = page.getByRole('button', { name: /Thử lại|Gửi lại|Tiếp tục/i }).first();
  if (await retry.isVisible()) await retry.click();
  else await page.getByTestId('submit-essay-button').click();
  assert.equal((await replay).status(), 201);
  await page.waitForURL('**/writing/result**');
  assert.equal(captures.length, 2);
  assert.ok(firstKey && acceptedId);
  assert.equal(captures[1].submissionId, acceptedId);
  assert.equal(captures[1].reusedKey, true);
  assert.equal(captures[1].samePayload, true);
  await expect(page.getByTestId('immutable-annotated-essay')).toContainText('Compared with new highways');
  return { submissionId: acceptedId, attempts: captures.length };
});

function wavFile(part = 1) {
  const samples = 16000 * 4;
  const bytes = Buffer.alloc(44 + samples * 2);
  bytes.write('RIFF', 0);
  bytes.writeUInt32LE(bytes.length - 8, 4);
  bytes.write('WAVEfmt ', 8);
  bytes.writeUInt32LE(16, 16);
  bytes.writeUInt16LE(1, 20);
  bytes.writeUInt16LE(1, 22);
  bytes.writeUInt32LE(16000, 24);
  bytes.writeUInt32LE(32000, 28);
  bytes.writeUInt16LE(2, 32);
  bytes.writeUInt16LE(16, 34);
  bytes.write('data', 36);
  bytes.writeUInt32LE(samples * 2, 40);
  for (let i = 0; i < samples; i++) bytes.writeInt16LE(Math.round(Math.sin(i * (0.08 + part * 0.006)) * 1500), 44 + i * 2);
  return { name: 'synthetic-part-' + part + '.wav', mimeType: 'audio/wav', buffer: bytes };
}

async function submitted(page, button, type) {
  const endpoint = '/api/v2/' + type + '/submissions';
  const output = page.waitForResponse(r => new URL(r.url()).pathname === endpoint && r.request().method() === 'POST');
  await page.getByTestId(button).click();
  const response = await output;
  assert.equal(response.status(), 201);
  return (await response.json()).submission_id;
}

if (env.FE24_EXTENDED === '1') {
  await run('real-general-training-task1', async page => {
    await login(page, primary);
    await page.goto('/writing/editor?task=task1&module=general&prompt=wt1-community-letter-02');
    await page.getByTestId('essay-editor-textarea').fill(
      '[synthetic_input; not an accuracy measurement] Dear Sir or Madam, '
      + 'I am writing about the condition of our community hall. I would be grateful if the council could '
      + 'repair the lighting and publish a more regular schedule. A local volunteer group could assist with the '
      + 'schedule and opening hours. Yours faithfully, A synthetic learner.',
    );
    await page.getByTestId('writing-consent-text-checkbox').check();
    const id = await submitted(page, 'submit-essay-button', 'writing');
    await page.waitForURL('**/writing/result**');
    await expect(page.getByTestId('writing-result-summary-card')).toContainText('General Training');
    return { submissionId: id };
  });

  await run('real-custom-writing-grounded-visual', async page => {
    assert(env.FE24_VISUAL_FILE, 'FE24_VISUAL_FILE is required');
    await login(page, primary);
    await page.goto('/writing/custom');
    await page.locator('#cw-task').selectOption('task1');
    await page.getByTestId('custom-writing-title-input').fill('City Bicycle Trips');
    await page.getByTestId('custom-writing-prompt-input').fill(
      'The bar chart below shows City Bicycle Trips (trips). Summarise the information '
      + 'by selecting and reporting the main features, and make comparisons where relevant.',
    );
    await page.locator('#cw-stim-src').selectOption('private_upload');
    const upload = page.waitForResponse(r => r.url().endsWith('/api/v2/writing/visual-assets') && r.status() === 201);
    upload.catch(() => {});
    await page.getByTestId('custom-writing-visual-input').setInputFiles(env.FE24_VISUAL_FILE);
    await page.getByText('Tôi xác nhận đã nhập lại đầy đủ', { exact: false }).click();
    await page.getByTestId('custom-writing-essay-textarea').fill(
      '[synthetic_input; not an accuracy measurement] The chart compares how many bicycle trips were taken in the city. '
      + 'Elm recorded 58 trips, whereas Birch recorded 24 trips. Overall the counts varied substantially across categories. '
      + 'Elm recorded more than twice as many as Birch. These differences can be seen from the height of the bars.',
    );
    await page.getByTestId('custom-writing-consent-text').check();
    const id = await submitted(page, 'custom-writing-submit-button', 'writing');
    await page.waitForURL('**/writing/result**');
    await expect(page.getByTestId('writing-overall-band-pill')).toContainText(/\d/);
    const asset = await (await upload).json();
    const fixtureSha256 = createHash('sha256').update(await fs.readFile(env.FE24_VISUAL_FILE)).digest('hex');
    assert.equal(asset.sha256, fixtureSha256);
    const assessmentId = new URL(page.url()).searchParams.get('assessment_id');
    const result = await page.request.get('/api/v2/assessments/' + assessmentId, {
      headers: { 'X-SW-API-Profile': 'custom-practice-v1' },
    });
    assert.equal(result.status(), 200);
    const assessment = await result.json();
    assert.equal(assessment.visual_grounding.visual_asset_id, asset.visual_asset_id);
    assert.equal(assessment.visual_grounding.grounding_status, 'grounded');
    assert(assessment.visual_grounding.verified_facts_count > 0);
    assert.equal(typeof assessment.criteria.find(row => row.code === 'TA').band, 'number');
    assert.equal(typeof assessment.overall_estimate, 'number');
    return { submissionId: id, assessmentId, visual_asset_id: asset.visual_asset_id, fixtureSha256,
      requestId: result.headers()['x-request-id'], grounding: assessment.visual_grounding };
  });

  await run('real-speaking-single-and-full', async page => {
    await login(page, primary);
    await page.goto('/speaking/practice');
    await page.getByTestId('speaking-audio-file-input').setInputFiles(wavFile());
    await page.getByTestId('speaking-consent-audio').check();
    await page.getByTestId('speaking-consent-text').check();
    const single = await submitted(page, 'submit-speaking-button', 'speaking');
    await page.waitForURL('**/speaking/result**');
    await expect(page.getByTestId('speaking-criterion-P')).toContainText('Chưa chấm');
    await page.goto('/speaking/mock');
    for (const part of [1, 2, 3]) {
      const slot = page.getByTestId('full-speaking-slot-part' + part);
      await slot.click();
      await page.locator('input[type="file"]').setInputFiles(wavFile(part));
      await expect(slot).toContainText(/Đã lưu|Đã tải lên/);
    }
    await page.getByTestId('full-speaking-consent-audio').check();
    await page.getByTestId('full-speaking-consent-text').check();
    const full = await submitted(page, 'full-speaking-submit-button', 'speaking');
    await page.waitForURL('**/speaking/result**');
    await expect(page.getByTestId('speaking-result-summary-card')).toBeVisible();
    await expect(page.getByTestId('speaking-criterion-P')).toContainText('Chưa chấm');
    return { singleSubmissionId: single, fullSubmissionId: full };
  });

  await run('real-custom-speaking-single-question', async page => {
    await login(page, primary);
    await page.goto('/speaking/custom');
    await page.locator('#cs-title').fill('FE24 synthetic public parks');
    await page.getByTestId('custom-speaking-prompt-input').fill(
      '[synthetic_input; not an accuracy measurement] What is your favourite public park?',
    );
    await page.locator('input[type="file"]').setInputFiles(wavFile());
    const id = await submitted(page, 'custom-speaking-submit-button', 'speaking');
    await page.waitForURL('**/speaking/result**');
    await expect(page.getByTestId('speaking-overall-band-pill')).toContainText('Chưa chấm');
    return { submissionId: id };
  });

  await run('real-question-bank-create-filter', async page => {
    await login(page, primary);
    await page.goto('/question-bank');
    await page.getByTestId('qbank-open-create-modal').click();
    const title = 'FE24 synthetic city parks ' + Date.now();
    await page.getByTestId('qbank-create-title-input').fill(title);
    await page.getByTestId('qbank-create-prompt-input').fill(
      '[synthetic_input; not an accuracy measurement] Should towns invest more in playgrounds?',
    );
    const create = page.waitForResponse(r => r.url().endsWith('/api/v2/questions') && r.request().method() === 'POST');
    await page.getByTestId('qbank-create-submit-button').click();
    const response = await create;
    assert.equal(response.status(), 201);
    await expect(page.locator('main')).toContainText(title);
    await page.locator('#qbank-search').fill(title);
    await expect(page.locator('main')).toContainText(title);
    return { questionId: (await response.json()).question_id };
  });

  for (const module of ['academic', 'general_training']) {
    await run('real-full-writing-composite-' + module, async page => {
      await login(page, primary);
      await page.goto('/writing/mock');
      await page.locator('#fw-module-select').selectOption(module);
      if (module === 'academic' && env.FE24_CURRENT_SOLAR === '1') {
        const chart = page.locator('.chart-evidence-box');
        await expect(page.locator('.prompt-pane')).toContainText('Household Solar Adoption');
        for (const region of ['North Coast', 'Central Valley', 'Highland Basin']) {
          await expect(chart).toContainText(region);
        }
        await page.screenshot({ path: path.join(output, 'solar-task1-catalog-chart.png') });
      }
      const task1 = module === 'academic'
        ? '[synthetic_input; not an accuracy measurement] The bar chart compares the adoption of solar energy '
          + 'in households across three regions in 2018, 2021 and 2024. Overall, the rates rose in each region. North Coast '
          + 'increased from 12% to 39% and Central Valley reached 44%. Highland Basin remained lowest, reaching 14% in 2024.'
        : '[synthetic_input; not an accuracy measurement] Dear Sir or Madam, I am writing about the community hall. '
          + 'Please consider improving the lighting and publishing the new event timetable for local residents. '
          + 'I would be pleased to offer help from our volunteer group. Yours faithfully, A synthetic learner.';
      await page.getByTestId('full-writing-textarea').fill(task1);
      await page.getByTestId('full-writing-tab-task2').click();
      await page.getByTestId('full-writing-textarea').fill(original);
      await page.getByTestId('full-writing-consent-checkbox').check();
      const first = page.waitForResponse(r => r.url().endsWith('/api/v2/writing/submissions') && r.request().method() === 'POST');
      // Subscribe before submission can reach the composite service.
      const compositeResponse = page.waitForResponse(r => r.url().endsWith('/api/v2/writing/composites') &&
        r.request().method() === 'POST');
      compositeResponse.catch(() => {});
      await page.getByTestId('full-writing-submit-button').click();
      const firstResponse = await first;
      if (!firstResponse.ok()) {
        const apiError = (await firstResponse.json()).error;
        const submitted = firstResponse.request().postDataJSON();
        throw new Error('Task 1 ' + firstResponse.status() + ' ' + apiError.code
          + ' approved_stimulus_id=' + submitted.approved_stimulus_id);
      }
      if (module === 'academic' && env.FE24_CURRENT_SOLAR === '1') {
        assert.equal(firstResponse.request().postDataJSON().approved_stimulus_id, 'acad-solar-bar-2018-2024-v1');
      }
      const response = await compositeResponse;
      assert.equal(response.status(), 201);
      await page.waitForURL('**/writing/result**');
      await expect(page.getByTestId('writing-composite-banner')).toBeVisible();
      const composite = await response.json();
      const result1 = await page.request.get('/api/v2/assessments/' + composite.task1_assessment_id,
        { headers: { 'X-SW-API-Profile': 'custom-practice-v1' } });
      const result2 = await page.request.get('/api/v2/assessments/' + composite.task2_assessment_id,
        { headers: { 'X-SW-API-Profile': 'custom-practice-v1' } });
      assert.equal(result1.status(), 200);
      assert.equal(result2.status(), 200);
      const task1Assessment = await result1.json();
      const task2Assessment = await result2.json();
      assert.equal(composite.weight_policy, 'sw-writing-1to2-v1');
      assert.equal(composite.rounding_version, 'sw-rounding-v1');
      const weighted = (composite.task1_band + (composite.task2_band * 2)) / 3;
      assert.equal(composite.writing_band_estimate, Math.round(weighted * 2) / 2);
      assert.equal(composite.is_four_skill_ielts_overall, false);
      assert.equal(task1Assessment.task, 'task1');
      assert.equal(task2Assessment.task, 'task2');
      assert.equal(composite.task1_band, task1Assessment.overall_estimate);
      assert.equal(composite.task2_band, task2Assessment.overall_estimate);
      return { compositeId: composite.composite_id, task1AssessmentId: composite.task1_assessment_id,
        task2AssessmentId: composite.task2_assessment_id, writingBandEstimate: composite.writing_band_estimate,
        task1SubmissionId: task1Assessment.submission_id, task2SubmissionId: task2Assessment.submission_id };
    });
  }
}

if (env.FE24_RECOVERY === '1') {
  await run('real-storage-quota-blocks-dispatch-with-draft', async (page, context, captures) => {
    await context.addInitScript(() => {
      const original = Storage.prototype.setItem;
      Storage.prototype.setItem = function (key, value) {
        if (window.blockFE24PipelineSave && key.includes(':pipelines:')) {
          throw new DOMException('Synthetic quota failure', 'QuotaExceededError');
        }
        return original.call(this, key, value);
      };
    });
    await login(page, primary);
    await page.goto(studio);
    const visibleDraft = page.getByTestId('essay-editor-textarea');
    await visibleDraft.fill(original);
    await expect(page.getByTestId('draft-save-status')).toContainText('Đã lưu');
    await page.getByTestId('writing-consent-text-checkbox').check();
    const dispatches = [];
    page.on('request', request => {
      if (request.method() === 'POST' && request.url().endsWith('/api/v2/writing/submissions')) dispatches.push(true);
    });
    await page.evaluate(() => { window.blockFE24PipelineSave = true; });
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('writing-submit-error-alert')).toBeVisible();
    assert.equal(dispatches.length, 0);
    await expect(visibleDraft).toHaveValue(original);
    captures.push({ quotaFailureBeforeDispatch: true, preservedDraft: true, sent: dispatches.length });
    await page.evaluate(() => { window.blockFE24PipelineSave = false; });
    const id = await submitted(page, 'submit-essay-button', 'writing');
    await page.waitForURL('**/writing/result**');
    assert.equal(dispatches.length, 1);
    return { submissionId: id, requestCountAfterStorageRecovery: dispatches.length };
  });

  await run('real-write-lost-response-reload-owner-recovery', async (page, context, captures) => {
    await login(page, primary);
    await page.goto(studio);
    let firstKey;
    let firstPayload;
    let acceptedId;
    await context.route('**/api/v2/writing/submissions', async route => {
      const request = route.request();
      if (request.method() !== 'POST') return route.continue();
      const key = request.headers()['idempotency-key'];
      const payload = request.postData();
      const response = await route.fetch();
      const body = await response.json();
      captures.push({ status: response.status(), submissionId: body.submission_id,
        reusedKey: !firstKey || firstKey === key, samePayload: !firstPayload || firstPayload === payload });
      if (!firstKey) {
        firstKey = key;
        firstPayload = payload;
        acceptedId = body.submission_id;
        return route.abort('connectionreset');
      }
      return route.fulfill({ response });
    });
    await page.getByTestId('essay-editor-textarea').fill(original);
    await page.getByTestId('writing-consent-text-checkbox').check();
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('writing-submit-error-alert')).toBeVisible();
    assert.equal(captures.length, 1);
    assert.equal(captures[0].status, 201);
    await page.reload();
    await expect(page.getByTestId('essay-editor-textarea')).toHaveValue(original);
    await page.getByTestId('essay-editor-textarea').fill(revised);
    await page.getByTestId('writing-consent-text-checkbox').check();
    await page.getByTestId('submit-essay-button').click();
    await page.waitForURL('**/writing/result**');
    assert.equal(captures.length, 2);
    assert.equal(captures[1].status, 201);
    assert.equal(captures[1].submissionId, acceptedId);
    assert.equal(captures[1].reusedKey, true);
    assert.equal(captures[1].samePayload, true);
    await expect(page.getByTestId('immutable-annotated-essay')).not.toContainText('Revised draft after');
    return { submissionId: acceptedId, requestCount: captures.length };
  });

  await run('real-concurrent-two-tabs-one-write', async (page, context, captures) => {
    await login(page, primary);
    await page.goto(studio);
    const responses = [];
    let requests = 0;
    context.on('request', request => {
      if (request.method() === 'POST' && request.url().endsWith('/api/v2/writing/submissions')) requests++;
    });
    context.on('response', async response => {
      if (response.request().method() === 'POST' && response.url().endsWith('/api/v2/writing/submissions')) {
        const payload = await response.json();
        responses.push({ status: response.status(), id: payload.submission_id });
      }
    });
    await page.getByTestId('essay-editor-textarea').fill(original);
    await expect(page.getByTestId('draft-save-status')).toContainText('Đã lưu');
    await page.getByTestId('writing-consent-text-checkbox').check();
    const second = await context.newPage();
    second.setDefaultTimeout(10000);
    await second.goto(studio);
    await expect(second.getByTestId('essay-editor-textarea')).toHaveValue(original);
    await second.getByTestId('writing-consent-text-checkbox').check();
    await Promise.allSettled([
      page.getByTestId('submit-essay-button').click(),
      second.getByTestId('submit-essay-button').click(),
    ]);
    await Promise.any([page, second].map(tab => tab.waitForURL('**/writing/result**')));
    for (const tab of [page, second]) {
      if (!tab.url().includes('/writing/result')) {
        await expect(tab.getByTestId('writing-submit-error-alert')).toContainText(/đang|đợi/i);
        await tab.getByTestId('submit-essay-button').click();
        await tab.waitForURL('**/writing/result**');
      }
    }
    assert.equal(requests, 1);
    assert.equal(responses.length, 1);
    assert.equal(responses[0].status, 201);
    assert.equal(page.url(), second.url());
    captures.push({ requestCount: requests, sameResult: true });
    return { submissionId: responses[0].id };
  });
}

if (env.FE24_RECOVERY === '1') {
  await run('real-storage-failure-after-backend-acceptance', async (page, context, captures) => {
    await context.addInitScript(() => {
      const original = Storage.prototype.setItem;
      Storage.prototype.setItem = function (key, value) {
        if (window.blockFE24PipelineSave && key.includes(':pipelines:')) {
          throw new DOMException('Synthetic quota failure', 'QuotaExceededError');
        }
        return original.call(this, key, value);
      };
    });
    await login(page, primary);
    await page.goto(studio);
    let firstKey;
    let firstBody;
    await context.route('**/api/v2/writing/submissions', async route => {
      const request = route.request();
      if (request.method() !== 'POST') return route.continue();
      const key = request.headers()['idempotency-key'];
      const body = request.postData();
      const response = await route.fetch();
      const payload = await response.json();
      captures.push({ status: response.status(), id: payload.submission_id,
        reusedKey: !firstKey || firstKey === key, reusedPayload: !firstBody || firstBody === body });
      if (!firstKey) {
        firstKey = key;
        firstBody = body;
        await page.evaluate(() => { window.blockFE24PipelineSave = true; });
      }
      return route.fulfill({ response });
    });
    let assessmentPosts = 0;
    context.on('request', req => {
      if (req.method() === 'POST' && req.url().endsWith('/api/v2/assessments')) assessmentPosts++;
    });
    await page.getByTestId('essay-editor-textarea').fill(original);
    await page.getByTestId('writing-consent-text-checkbox').check();
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('writing-submit-error-alert')).toBeVisible();
    assert.equal(captures.length, 1);
    assert.equal(captures[0].status, 201);
    assert.equal(assessmentPosts, 0);
    await page.reload();
    await expect(page.getByTestId('essay-editor-textarea')).toHaveValue(original);
    await page.getByTestId('writing-consent-text-checkbox').check();
    await page.getByTestId('submit-essay-button').click();
    await page.waitForURL('**/writing/result**');
    assert.equal(captures.length, 2);
    assert.equal(captures[1].status, 201);
    assert.equal(captures[1].id, captures[0].id);
    assert.equal(captures[1].reusedKey, true);
    assert.equal(captures[1].reusedPayload, true);
    assert.equal(assessmentPosts, 1);
    return { submissionId: captures[0].id, assessmentPosts };
  });

  await run('real-full-speaking-part2-upload-response-loss-reload', async (page, context, captures) => {
    await login(page, primary);
    await page.goto('/speaking/mock');
    const uploadIds = new Map();
    let dropped = false;
    const receiptChecks = [];
    page.on('response', response => {
      const path = new URL(response.url()).pathname;
      if (response.request().method() === 'GET' && path.startsWith('/api/v2/speaking/audio-artifacts/')) {
        receiptChecks.push({ id: path.split('/').at(-1), status: response.status() });
      }
    });
    await context.route('**/api/v2/speaking/audio-artifacts', async route => {
      const request = route.request();
      if (request.method() !== 'POST') return route.continue();
      const body = request.postDataBuffer().toString('latin1');
      const part = body.match(/filename="full-(part[123])\.wav"/)?.[1];
      const key = request.headers()['idempotency-key'];
      const response = await route.fetch();
      const payload = await response.json();
      const kept = uploadIds.get(part);
      captures.push({ part, status: response.status(), artifactId: payload.audio_artifact_id,
        sameArtifact: !kept || kept.id === payload.audio_artifact_id,
        sameKey: !kept || kept.key === key });
      if (!kept) uploadIds.set(part, { key, id: payload.audio_artifact_id });
      if (part === 'part2' && !dropped) {
        dropped = true;
        return route.abort('connectionreset');
      }
      return route.fulfill({ response });
    });
    for (const part of [1, 2, 3]) {
      const slot = page.getByTestId('full-speaking-slot-part' + part);
      await slot.click();
      await page.locator('input[type="file"]').setInputFiles(wavFile(part));
      await expect(slot).toContainText(/Đã lưu|Đã tải lên/);
    }
    await page.getByTestId('full-speaking-consent-audio').check();
    await page.getByTestId('full-speaking-consent-text').check();
    await page.getByTestId('full-speaking-submit-button').click();
    await expect(page.getByTestId('full-speaking-rejected-banner')).toBeVisible();
    assert.deepEqual(captures.map(r => r.part), ['part1', 'part2']);
    assert.ok(captures.every(r => r.status === 201));
    await page.reload();
    for (const part of [1, 2, 3]) await expect(page.getByTestId('full-speaking-slot-part' + part)).toContainText(/Đã lưu|Đã tải lên/);
    await page.getByTestId('full-speaking-consent-audio').check();
    await page.getByTestId('full-speaking-consent-text').check();
    const response = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/api/v2/speaking/submissions'));
    await page.getByTestId('full-speaking-submit-button').click();
    const accepted = await response;
    const submitted = accepted.request().postDataJSON();
    const { submission_id: submissionId } = await accepted.json();
    await page.waitForURL('**/speaking/result**');
    if (env.FE24F_RECEIPTS === '1') {
      assert.deepEqual(captures.map(item => item.part), ['part1', 'part2', 'part2', 'part3']);
      const part1 = uploadIds.get('part1').id;
      assert.ok(receiptChecks.some(check => check.id === part1 && check.status === 200),
        'Part 1 artifact must be verified and reused without another POST');
      captures.push({ part1Verification: receiptChecks.find(check => check.id === part1 && check.status === 200) });
    }
    assert.equal(uploadIds.size, 3);
    assert.ok(captures.filter(row => row.part).every(r => r.status === 201 && r.sameArtifact && r.sameKey));
    assert.deepEqual(submitted.parts.map(part => part.audio_artifact_id),
      ['part1', 'part2', 'part3'].map(part => uploadIds.get(part).id));
    return { uploadRequests: captures.filter(row => row.part).length, uniqueArtifacts: uploadIds.size, submissionId };
  });
}

if (env.FE24F_AUTH_EXPIRY === '1') {
  async function expireSession(context) {
    const scoped = await context.cookies(origin.href);
    const cookie = scoped.find(c => c.name === 'sw_session');
    assert(cookie, 'Expected an actual FastAPI session cookie');
    assert(env.FE24F_PYTHON && env.FE24F_PG_PASSWORD_FILE);
    const hash = createHash('sha256').update(cookie.value).digest('hex');
    const expire = spawnSync(env.FE24F_PYTHON, [
      fileURLToPath(new URL('./expire-synthetic-session.py', import.meta.url)), env.FE24F_PG_PASSWORD_FILE,
    ], { input: hash, cwd: output, timeout: 8000, windowsHide: true });
    assert.equal(expire.status, 0, 'Server-side expiry update failed');
  }

  await run('real-expiry-draft-account-switch-and-recovery', async (page, context, captures) => {
    await login(page, primary);
    await page.goto(studio);
    const input = page.getByTestId('essay-editor-textarea');
    await input.fill(original);
    await expect(page.getByTestId('draft-save-status')).toContainText('Đã lưu');
    await page.getByTestId('writing-consent-text-checkbox').check();
    await expireSession(context);
    const blocked = page.waitForResponse(r => r.url().endsWith('/api/v2/writing/submissions') &&
      r.request().method() === 'POST');
    await page.getByTestId('submit-essay-button').click();
    assert.equal((await blocked).status(), 401);
    await expect(page.getByText(/Bản nháp khách/).first()).toBeVisible();
    await expect(input).toHaveValue('');
    await page.goto('/home');
    await expect(page.getByTestId('protected-route-auth-gate')).toBeVisible();
    await login(page, secondary);
    await page.goto(studio);
    await expect(input).toHaveValue('');
    await page.getByTestId('sidebar-logout-button').click();
    await page.waitForURL('**/login');
    await login(page, primary);
    await page.goto(studio);
    await expect(input).toHaveValue(original);
    await page.getByTestId('writing-consent-text-checkbox').check();
    const submissionId = await submitted(page, 'submit-essay-button', 'writing');
    await page.waitForURL('**/writing/result**');
    captures.push({ afterServerExpiry: 401, differentAccountDraft: 'empty', originalOwnerDraft: 'restored' });
    return { submissionId };
  });

  await run('real-expiry-after-acceptance-and-during-job-poll', async (page, context, captures) => {
    await login(page, primary);
    await page.goto(studio);
    let firstKey;
    let firstBody;
    let jobId;
    let beforePollExpired = false;
    await context.route('**/api/v2/writing/submissions', async route => {
      const req = route.request();
      if (req.method() !== 'POST') return route.continue();
      const response = await route.fetch();
      const payload = await response.json();
      const idempotencyKey = req.headers()['idempotency-key'];
      captures.push({ accepted: response.status(), submissionId: payload.submission_id,
        sameKey: !firstKey || idempotencyKey === firstKey, sameBody: !firstBody || req.postData() === firstBody });
      if (!firstKey) {
        firstKey = idempotencyKey;
        firstBody = req.postData();
        await expireSession(context);
        return route.abort('connectionreset');
      }
      return route.fulfill({ response });
    });
    await context.route('**/api/v2/assessments', async route => {
      if (route.request().method() !== 'POST') return route.continue();
      const response = await route.fetch();
      if (response.status() === 202) jobId = (await response.json()).job_id;
      return route.fulfill({ response });
    });
    await context.route('**/api/v2/jobs/*', async route => {
      if (route.request().method() !== 'GET' || !jobId || beforePollExpired) return route.continue();
      beforePollExpired = true;
      await expireSession(context);
      return route.continue();
    });
    const input = page.getByTestId('essay-editor-textarea');
    await input.fill(original);
    await page.getByTestId('writing-consent-text-checkbox').check();
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('writing-submit-error-alert')).toBeVisible();
    assert.equal(captures[0].accepted, 201);
    await page.reload();
    await expect(page.getByText(/Bản nháp khách/).first()).toBeVisible();
    await expect(input).toHaveValue('');
    await page.goto('/home');
    await expect(page.getByTestId('protected-route-auth-gate')).toBeVisible();
    await login(page, secondary);
    await page.goto(studio);
    await expect(input).toHaveValue('');
    assert.equal((await context.request.get('/api/v2/submissions/' + captures[0].submissionId,
      { headers: { 'X-SW-API-Profile': 'custom-practice-v1' } })).status(), 404);
    await page.getByTestId('sidebar-logout-button').click();
    await page.waitForURL('**/login');
    await login(page, primary);
    await page.goto(studio);
    await expect(input).toHaveValue(original);
    await input.fill(revised);
    await page.getByTestId('writing-consent-text-checkbox').check();
    const poll = page.waitForResponse(r => r.url().includes('/api/v2/jobs/') && r.status() === 401);
    await page.getByTestId('submit-essay-button').click();
    await poll;
    await expect(page.getByText(/Bản nháp khách/).first()).toBeVisible();
    await expect(input).toHaveValue('');
    await page.goto('/home');
    await expect(page.getByTestId('protected-route-auth-gate')).toBeVisible();
    assert.equal(captures.length, 2);
    assert.equal(captures[1].submissionId, captures[0].submissionId);
    assert.ok(captures[1].sameKey && captures[1].sameBody);
    assert(jobId && beforePollExpired);
    await login(page, primary);
    await page.goto(studio);
    await page.getByTestId('writing-consent-text-checkbox').check();
    await page.getByTestId('submit-essay-button').click();
    await page.waitForURL('**/writing/result**');
    assert.equal(captures.length, 2);
    await expect(page.getByTestId('immutable-annotated-essay')).not.toContainText('Revised draft after');
    return { submissionId: captures[0].submissionId, jobId };
  });

  await run('real-multi-tab-logout-and-browser-back', async (page, context, captures) => {
    await login(page, primary);
    const second = await context.newPage();
    second.setDefaultTimeout(12000);
    await second.goto(studio);
    const editor = second.getByTestId('essay-editor-textarea');
    await editor.fill(original);
    await expect(second.getByTestId('draft-save-status')).toContainText('Đã lưu');
    await page.getByTestId('sidebar-logout-button').click();
    await page.waitForURL('**/login');
    captures.push({ stage: 'primary logout HTTP acknowledged' });
    await expect(second.getByTestId('guest-draft-mode-badge')).toBeVisible();
    await expect(editor).toHaveValue('');
    captures.push({ stage: 'other tab clean guest namespace' });
    await second.goto('/home');
    await expect(second.getByTestId('protected-route-auth-gate')).toBeVisible();
    captures.push({ stage: 'other tab protected route gate' });
    await page.goBack();
    await expect(page.getByTestId('protected-route-auth-gate').or(page.getByTestId('login-submit-button'))).toBeVisible();
    captures.push({ stage: 'back kept anonymous', path: new URL(page.url()).pathname });
    await page.goto('/home');
    await expect(page.getByTestId('protected-route-auth-gate')).toBeVisible();
    await login(page, primary);
    await page.goto(studio);
    await expect(page.getByTestId('essay-editor-textarea')).toHaveValue(original);
    captures.push({ otherTabProtected: true, browserBackProtected: true, originalDraftRestored: true });
  });
}

if (env.FE24F_WEB_LOCKS === '1') {
  await run('real-web-locks-unavailable-blocks-write', async (page, context, captures) => {
    await login(page, primary);
    await page.goto(studio);
    await page.evaluate(() => Object.defineProperty(navigator, 'locks', { value: undefined }));
    await page.getByTestId('essay-editor-textarea').fill(original);
    await expect(page.getByTestId('draft-save-status')).toContainText('Đã lưu');
    await page.getByTestId('writing-consent-text-checkbox').check();
    let dispatched = 0;
    page.on('request', req => {
      if (req.method() === 'POST' && req.url().endsWith('/api/v2/writing/submissions')) dispatched++;
    });
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('writing-submit-error-alert')).toContainText(/trình duyệt|kết nối|HTTPS/i);
    await expect(page.getByTestId('essay-editor-textarea')).toHaveValue(original);
    assert.equal(dispatched, 0);
    captures.push({ browserLocksUnavailable: true, persistedDraft: true, dispatched });
  });
}

if (env.FE24FR_COMPOSITE_FAILURE === '1') {
  await run('frontend-composite-response-loss-keeps-individual-results', async (page, context, captures) => {
    await login(page, primary);
    await page.goto('/writing/mock');
    await page.locator('#fw-module-select').selectOption('academic');
    await page.getByTestId('full-writing-textarea').fill(
      '[synthetic_input; not an accuracy measurement] Solar adoption increased across North Coast, Central Valley '
      + 'and Highland Basin in each period. Central Valley had the largest share, 44% in 2024, while Highland Basin '
      + 'recorded the lowest rates. North Coast increased from 12% to 39%.',
    );
    await page.getByTestId('full-writing-tab-task2').click();
    await page.getByTestId('full-writing-textarea').fill(original);
    await page.getByTestId('full-writing-consent-checkbox').check();
    const acceptedComposites = [];
    await context.route('**/api/v2/writing/composites', async route => {
      if (route.request().method() !== 'POST') return route.continue();
      const response = await route.fetch();
      const data = await response.json();
      acceptedComposites.push({status: response.status(), compositeId: data.composite_id,
        task1AssessmentId: data.task1_assessment_id, task2AssessmentId: data.task2_assessment_id});
      return route.abort('connectionreset');
    });
    await page.getByTestId('full-writing-submit-button').click();
    const notice = page.getByTestId('full-writing-rejected-banner');
    await expect(notice).toContainText('Hai kết quả riêng vẫn có thể xem.');
    await expect(notice.getByRole('link')).toHaveCount(2);
    assert.equal(acceptedComposites.length, 1);
    const composite = acceptedComposites[0];
    assert.equal(composite.status, 201);
    const result = { ...composite };
    for (const task of [1, 2]) {
      const id = composite['task' + task + 'AssessmentId'];
      await expect(notice.getByRole('link', { name: 'Xem kết quả Task ' + task }))
        .toHaveAttribute('href', '/writing/result?assessment_id=' + id);
      const response = await page.request.get('/api/v2/assessments/' + id, {
        headers: { 'X-SW-API-Profile': 'custom-practice-v1' },
      });
      assert.equal(response.status(), 200);
      const individual = await response.json();
      assert.equal(individual.task, 'task' + task);
      result['task' + task + 'SubmissionId'] = individual.submission_id;
    }
    captures.push({ injectedTransportLoss: true, individualLinksIntact: true, acceptedComposites });
    return result;
  });
}

if (env.FE24F_QUOTA_UI === '1') {
  await run('frontend-quota-exhausted-state-injected-job-response', async (page, context, captures) => {
    await login(page, primary);
    await page.goto(studio);
    let fetchedResult = false;
    let injected = 0;
    let retryRequests = 0;
    let submissionPosts = 0;
    let assessmentPosts = 0;
    context.on('request', req => {
      const requestPath = new URL(req.url()).pathname;
      if (req.method() === 'GET' && requestPath.startsWith('/api/v2/assessments/')) fetchedResult = true;
      if (req.method() === 'POST' && requestPath === '/api/v2/writing/submissions') submissionPosts++;
      if (req.method() === 'POST' && requestPath === '/api/v2/assessments') assessmentPosts++;
      if (req.method() === 'POST' && requestPath.endsWith('/retry')) retryRequests++;
    });
    const accepted = page.waitForResponse(r => r.request().method() === 'POST' &&
      r.url().endsWith('/api/v2/assessments') && r.status() === 202);
    accepted.catch(() => {});
    await context.route('**/api/v2/jobs/*', async route => {
      const req = route.request();
      if (req.method() !== 'GET') return route.continue();
      const response = await route.fetch();
      if (!response.ok()) return route.fulfill({ response });
      const job = await response.json();
      injected++;
      return route.fulfill({ response, json: {
        ...job, state: 'failed', pipeline_stage: 'terminal', reason_code: 'quota_exhausted', retry_after_seconds: null,
      }});
    });
    await page.getByTestId('essay-editor-textarea').fill(original);
    await page.getByTestId('writing-consent-text-checkbox').check();
    await page.getByTestId('submit-essay-button').click();
    const alert = page.getByTestId('writing-submit-error-alert');
    await expect(alert).toContainText('Đã hết hạn mức chấm hiện tại');
    await expect(alert).toContainText('Máy chủ đã lưu bài nộp.');
    await expect(alert).toContainText('Nhật ký bài nộp');
    await expect(alert).toContainText('trên cùng bài');
    await expect(alert).not.toContainText('quota_exhausted');
    await expect(page.getByTestId('essay-editor-textarea')).toHaveValue(original);
    assert.equal(fetchedResult, false);
    assert.equal(injected, 1);
    assert.equal(submissionPosts, 1);
    assert.equal(assessmentPosts, 1);
    assert.equal(retryRequests, 0);
    const job = await (await accepted).json();
    captures.push({ responseMode: 'injected job response only', fixtureCode: 'quota_exhausted',
      stayedOnDraft: true, resultNotFetched: !fetchedResult, injected, submissionPosts, assessmentPosts, retryRequests });
    return { submissionId: job.submission_id, assessmentId: job.assessment_id, jobId: job.job_id };
  });
}

healthActive = false;
clearInterval(healthTimer);
await pendingHealth;
assert(await checkHealth(), 'Frontend exact build or backend capability probe failed after tests');
await fs.writeFile(path.join(output, 'health-ledger.json'), JSON.stringify(health, null, 2));
await browser.close();
await fs.writeFile(path.join(output, 'real-browser-results.json'), JSON.stringify(journeys, null, 2));
for (const found of journeys) console.log(found.status, found.name, found.detail ?? '');
process.exitCode = journeys.some(journey => journey.status !== 'PASS') ? 1 : 0;
