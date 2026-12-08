import { type Page, expect, test } from '@playwright/test';

interface StubUser {
  readonly user_id: string;
  readonly email: string;
  readonly display_name: string;
  readonly locale: 'vi' | 'en';
}

const TEST_USER_A: StubUser = {
  user_id: '01939b10-4a00-7000-8000-000000000071',
  email: 'learner1@example.invalid',
  display_name: 'Learner One',
  locale: 'vi',
};

const TEST_USER_B: StubUser = {
  user_id: '01939b10-4a00-7000-8000-000000000072',
  email: 'learner2@example.invalid',
  display_name: 'Learner Two',
  locale: 'en',
};

const PROMPT_TEXTS: Record<string, string> = {
  'wt2-urban-transit-01':
    '[Synthetic Practice Item] Many municipal governments allocate most transport funding to widening urban highways, whereas others argue that electrified rail and bus rapid transit deserve priority. Discuss both views and give your own opinion. Write at least 250 words.',
  'wt2-remote-work-02':
    '[Synthetic Practice Item] Full-time remote work allows employees to live far from business districts. To what extent do the benefits of this trend for local communities outweigh the drawbacks? Write at least 250 words.',
  'wt1-municipal-water-01':
    '[Synthetic Practice Item] The synthetic table and uploaded chart show annual municipal water usage (in million cubic metres) across Residential, Agricultural, and Industrial sectors in a coastal city between 2005 and 2025. Summarise the main features and make comparisons where relevant. Write at least 150 words.',
  'wt1-community-letter-02':
    '[Synthetic Practice Item] Your local public library currently closes at 5:00 PM on weekdays. Write a letter to the library director explaining why evening hours would benefit adult learners, suggesting a practical schedule, and offering volunteer support. Write at least 150 words.',
};

async function installResumeStubApi(
  page: Page,
  initialUser: StubUser | null = null,
): Promise<{
  getActiveUser: () => StubUser | null;
}> {
  let activeUser: StubUser | null = initialUser;
  let csrfSeq = 1;
  let activeCsrf = `csrf_fe11b01_${csrfSeq}`;

  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());

    if (url.pathname === '/api/v1/capabilities') {
      return route.fulfill({
        status: 200,
        json: {
          contract_version: 'sw-api-v1',
          features: [
            {
              id: 'writing.task2.scoring',
              skill: 'writing',
              task: 'task2',
              status: 'ready',
              reason: 'Stub ready for Task 2',
              modes: ['daily', 'advanced'],
            },
            {
              id: 'writing.task1.scoring',
              skill: 'writing',
              task: 'task1',
              status: 'unavailable',
              reason: 'Task 1 live scoring gated in v1; local draft practice active.',
              modes: ['daily', 'advanced'],
            },
          ],
          providers: [
            {
              provider_id: 'deterministic-synthetic-stub',
              modality: 'text',
              status: 'experimental',
              reason: 'Local HTTP stub',
              requires_cloud_consent: false,
              supports_byok: false,
            },
          ],
        },
      });
    }

    if (url.pathname === '/api/v1/auth/csrf') {
      return route.fulfill({
        status: 200,
        json: { csrf_token: activeCsrf },
      });
    }

    if (url.pathname === '/api/v1/auth/me') {
      if (!activeUser) {
        return route.fulfill({
          status: 401,
          json: {
            error: {
              code: 'unauthenticated',
              message: 'No active invitation session.',
              retryable: false,
              request_id: 'req_fe11b01_me_401',
            },
          },
        });
      }
      return route.fulfill({
        status: 200,
        json: {
          user: activeUser,
          csrf_token: activeCsrf,
          expires_at: '2099-12-31T23:59:59Z',
        },
      });
    }

    if (url.pathname === '/api/v1/auth/login') {
      const payload = (route.request().postDataJSON() ?? {}) as {
        email?: string;
      };
      const email = String(payload.email ?? '').trim().toLowerCase();
      activeUser =
        email === TEST_USER_B.email.toLowerCase() ? TEST_USER_B : TEST_USER_A;
      csrfSeq += 1;
      activeCsrf = `csrf_fe11b01_${csrfSeq}`;
      return route.fulfill({
        status: 200,
        json: {
          user: activeUser,
          csrf_token: activeCsrf,
          expires_at: '2099-12-31T23:59:59Z',
        },
      });
    }

    if (url.pathname === '/api/v1/auth/logout') {
      activeUser = null;
      csrfSeq += 1;
      activeCsrf = `csrf_fe11b01_${csrfSeq}`;
      return route.fulfill({
        status: 200,
        json: { status: 'logged_out' },
      });
    }

    return route.fulfill({
      status: 404,
      json: {
        error: {
          code: 'not_found',
          message: 'Not found in stub',
          retryable: false,
          request_id: 'req_fe11b01_404',
        },
      },
    });
  });

  return {
    getActiveUser: () => activeUser,
  };
}

async function signInOnOverview(page: Page, user: StubUser): Promise<void> {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/');
  await expect(page.getByTestId('login-email-input')).toBeVisible();
  await page.getByTestId('login-email-input').fill(user.email);
  await page
    .getByTestId('login-password-input')
    .fill('InviteOnly-Test-Pass-2026!');
  await page.getByTestId('login-invite-input').fill('INV-SW-2026-TEST');
  await page.getByTestId('login-submit-button').click();
  await expect(page.getByTestId('overview-signed-in-panel')).toBeVisible();
  await expect(page.getByTestId('signed-in-email')).toHaveText(user.email);
}

function buildDraftKey(
  userId: string,
  task: 'task1' | 'task2',
  promptId: string,
): string {
  return `ielts_ai_lab:v1:draft:${encodeURIComponent(userId)}:writing:${encodeURIComponent(task)}:${encodeURIComponent(promptId)}`;
}

test.describe('FE-11B-01: Writing Draft Resume Destination & Prompt Hydration Integrity (R01-R10)', () => {
  test('R01: Task 2 default prompt (wt2-urban-transit-01) resume from Overview preserves prompt, task, module, mode, and exact draft text', async ({
    page,
  }) => {
    await installResumeStubApi(page, null);
    await signInOnOverview(page, TEST_USER_A);

    await page.goto('/writing/task2');
    const editor = page.getByTestId('essay-editor-textarea');
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-urban-transit-01',
    );

    await page.getByTestId('mode-radio-advanced').check();
    await expect(page.getByTestId('mode-radio-advanced')).toBeChecked();

    const draftText =
      'synthetic_input; not an accuracy measurement. R01 default Task 2 Urban Transit draft in advanced mode.';
    await editor.fill(draftText);
    await expect(page.getByTestId('draft-save-status')).toContainText(
      /Đã lưu trên thiết bị|Saved/i,
    );

    await page.locator('.desktop-rail nav a[href="/"]').click();
    await expect(page.getByTestId('overview-signed-in-panel')).toBeVisible();

    const resumeLink = page.getByTestId(
      'resume-draft-task2-wt2-urban-transit-01',
    );
    await expect(resumeLink).toBeVisible();
    const href = await resumeLink.getAttribute('href');
    expect(href).toBeTruthy();

    const parsed = new URL(href!, 'http://127.0.0.1');
    expect(parsed.pathname).toBe('/writing/task2');
    expect(parsed.searchParams.get('task')).toBe('task2');
    expect(parsed.searchParams.get('module')).toBe('academic');
    expect(parsed.searchParams.get('prompt')).toBe('wt2-urban-transit-01');
    expect(parsed.searchParams.get('mode')).toBe('advanced');

    await resumeLink.click();
    await page.waitForURL('**/writing/task2**');
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-urban-transit-01',
      { timeout: 5000 },
    );
    await expect(page.getByTestId('mode-radio-advanced')).toBeChecked({
      timeout: 5000,
    });
    await expect(editor).toHaveValue(draftText, { timeout: 5000 });
  });

  test('R02: Task 2 non-default prompt (wt2-remote-work-02) resume from Overview restores exact prompt and draft without touching wt2-urban-transit-01', async ({
    page,
  }) => {
    await installResumeStubApi(page, null);
    await signInOnOverview(page, TEST_USER_A);

    await page.goto('/writing/task2');
    const editor = page.getByTestId('essay-editor-textarea');
    await expect(editor).toBeEnabled();

    await page.getByTestId('prompt-select').selectOption('wt2-remote-work-02');
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-remote-work-02',
    );

    const remoteDraft =
      'synthetic_input; not an accuracy measurement. R02 non-default Task 2 Remote Work draft.';
    await editor.fill(remoteDraft);
    await expect(page.getByTestId('draft-save-status')).toContainText(
      /Đã lưu trên thiết bị|Saved/i,
    );

    await page.locator('.desktop-rail nav a[href="/"]').click();
    await expect(page.getByTestId('overview-signed-in-panel')).toBeVisible();

    const resumeLink = page.getByTestId('resume-draft-task2-wt2-remote-work-02');
    await expect(resumeLink).toBeVisible();
    const href = await resumeLink.getAttribute('href');
    await resumeLink.click();

    await page.waitForURL('**/writing/task2**');
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-remote-work-02',
      { timeout: 5000 },
    );
    await expect(editor).toHaveValue(remoteDraft, { timeout: 5000 });

    const parsed = new URL(href!, 'http://127.0.0.1');
    expect(parsed.pathname).toBe('/writing/task2');
    expect(parsed.searchParams.get('task')).toBe('task2');
    expect(parsed.searchParams.get('module')).toBe('general');
    expect(parsed.searchParams.get('prompt')).toBe('wt2-remote-work-02');
    expect(parsed.searchParams.get('mode')).toBe('daily');

    const urbanKey = buildDraftKey(
      TEST_USER_A.user_id,
      'task2',
      'wt2-urban-transit-01',
    );
    const urbanStored = await page.evaluate(
      (k) => localStorage.getItem(k),
      urbanKey,
    );
    expect(urbanStored).toBeNull();
  });

  test('R03: Task 1 resume from Overview restores Task 1 radio, module, prompt-select, and exact draft for both Academic and General prompts', async ({
    page,
  }) => {
    await installResumeStubApi(page, null);
    await signInOnOverview(page, TEST_USER_A);

    // 1. Academic Task 1 (wt1-municipal-water-01)
    await page.goto('/writing');
    const editor = page.getByTestId('essay-editor-textarea');
    await expect(editor).toBeEnabled();

    await page.getByTestId('radio-task1').check();
    await expect(page.getByTestId('radio-task1')).toBeChecked();
    await expect(
      page.locator('input[name="writing_module"][value="academic"]'),
    ).toBeChecked();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt1-municipal-water-01',
    );

    const waterDraft =
      'synthetic_input; not an accuracy measurement. R03 Academic Task 1 municipal water chart summary.';
    await editor.fill(waterDraft);
    await expect(page.getByTestId('draft-save-status')).toContainText(
      /Đã lưu trên thiết bị|Saved/i,
    );

    await page.locator('.desktop-rail nav a[href="/"]').click();
    await expect(page.getByTestId('overview-signed-in-panel')).toBeVisible();

    const waterResumeLink = page.getByTestId(
      'resume-draft-task1-wt1-municipal-water-01',
    );
    await expect(waterResumeLink).toBeVisible();
    const waterHref = await waterResumeLink.getAttribute('href');
    await waterResumeLink.click();

    await page.waitForURL('**/writing**');
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('radio-task1')).toBeChecked({
      timeout: 5000,
    });
    await expect(
      page.locator('input[name="writing_module"][value="academic"]'),
    ).toBeChecked({ timeout: 5000 });
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt1-municipal-water-01',
      { timeout: 5000 },
    );
    await expect(editor).toHaveValue(waterDraft, { timeout: 5000 });

    const parsedWater = new URL(waterHref!, 'http://127.0.0.1');
    expect(parsedWater.pathname).toBe('/writing');
    expect(parsedWater.searchParams.get('task')).toBe('task1');
    expect(parsedWater.searchParams.get('module')).toBe('academic');
    expect(parsedWater.searchParams.get('prompt')).toBe(
      'wt1-municipal-water-01',
    );

    // 2. General Task 1 (wt1-community-letter-02)
    await page.locator('input[name="writing_module"][value="general"]').check();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt1-community-letter-02',
    );
    await page.getByTestId('mode-radio-advanced').check();

    const letterDraft =
      'synthetic_input; not an accuracy measurement. R03 General Task 1 library evening hours letter.';
    await editor.fill(letterDraft);
    await expect(page.getByTestId('draft-save-status')).toContainText(
      /Đã lưu trên thiết bị|Saved/i,
    );

    await page.locator('.desktop-rail nav a[href="/"]').click();
    await expect(page.getByTestId('overview-signed-in-panel')).toBeVisible();

    const letterResumeLink = page.getByTestId(
      'resume-draft-task1-wt1-community-letter-02',
    );
    await expect(letterResumeLink).toBeVisible();
    const letterHref = await letterResumeLink.getAttribute('href');
    await letterResumeLink.click();

    await page.waitForURL('**/writing**');
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('radio-task1')).toBeChecked({
      timeout: 5000,
    });
    await expect(
      page.locator('input[name="writing_module"][value="general"]'),
    ).toBeChecked({ timeout: 5000 });
    await expect(page.getByTestId('mode-radio-advanced')).toBeChecked({
      timeout: 5000,
    });
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt1-community-letter-02',
      { timeout: 5000 },
    );
    await expect(editor).toHaveValue(letterDraft, { timeout: 5000 });

    const parsedLetter = new URL(letterHref!, 'http://127.0.0.1');
    expect(parsedLetter.pathname).toBe('/writing');
    expect(parsedLetter.searchParams.get('task')).toBe('task1');
    expect(parsedLetter.searchParams.get('module')).toBe('general');
    expect(parsedLetter.searchParams.get('prompt')).toBe(
      'wt1-community-letter-02',
    );
    expect(parsedLetter.searchParams.get('mode')).toBe('advanced');
  });

  test('R04: Two Task 2 prompts saved for the same user list separately on Overview and resume with zero cross-prompt overwrite', async ({
    page,
  }) => {
    await installResumeStubApi(page, null);
    await signInOnOverview(page, TEST_USER_A);

    await page.goto('/writing/task2');
    const editor = page.getByTestId('essay-editor-textarea');
    await expect(editor).toBeEnabled();

    const urbanText =
      'synthetic_input; not an accuracy measurement. R04 Urban Transit distinct draft.';
    await editor.fill(urbanText);
    await expect(page.getByTestId('draft-save-status')).toContainText(
      /Đã lưu trên thiết bị|Saved/i,
    );

    await page.getByTestId('prompt-select').selectOption('wt2-remote-work-02');
    await expect(editor).toHaveValue('');
    await page.getByTestId('mode-radio-advanced').check();

    const remoteText =
      'synthetic_input; not an accuracy measurement. R04 Remote Work distinct draft.';
    await editor.fill(remoteText);
    await expect(page.getByTestId('draft-save-status')).toContainText(
      /Đã lưu trên thiết bị|Saved/i,
    );

    await page.locator('.desktop-rail nav a[href="/"]').click();
    await expect(page.getByTestId('user-active-drafts')).toBeVisible();
    await expect(
      page.getByTestId('resume-draft-task2-wt2-urban-transit-01'),
    ).toBeVisible();
    await expect(
      page.getByTestId('resume-draft-task2-wt2-remote-work-02'),
    ).toBeVisible();

    // Resume non-default prompt first -> must show ONLY Remote Work draft
    await page.getByTestId('resume-draft-task2-wt2-remote-work-02').click();
    await page.waitForURL('**/writing/task2**');
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-remote-work-02',
      { timeout: 5000 },
    );
    await expect(page.getByTestId('mode-radio-advanced')).toBeChecked({
      timeout: 5000,
    });
    await expect(editor).toHaveValue(remoteText, { timeout: 5000 });

    // Return to Overview and resume default prompt -> must show ONLY Urban Transit draft
    await page.locator('.desktop-rail nav a[href="/"]').click();
    await expect(page.getByTestId('user-active-drafts')).toBeVisible();
    await page.getByTestId('resume-draft-task2-wt2-urban-transit-01').click();
    await page.waitForURL('**/writing/task2**');
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-urban-transit-01',
      { timeout: 5000 },
    );
    await expect(page.getByTestId('mode-radio-daily')).toBeChecked({
      timeout: 5000,
    });
    await expect(editor).toHaveValue(urbanText, { timeout: 5000 });

    const storedPair = await page.evaluate(
      ({ k1, k2 }) => ({
        urban: localStorage.getItem(k1),
        remote: localStorage.getItem(k2),
      }),
      {
        k1: buildDraftKey(
          TEST_USER_A.user_id,
          'task2',
          'wt2-urban-transit-01',
        ),
        k2: buildDraftKey(TEST_USER_A.user_id, 'task2', 'wt2-remote-work-02'),
      },
    );
    expect(storedPair.urban).toContain(urbanText);
    expect(storedPair.remote).toContain(remoteText);
  });

  test('R05: Task 1 and Task 2 drafts saved simultaneously resume into their exact task and prompt scopes without collision', async ({
    page,
  }) => {
    await installResumeStubApi(page, null);
    await signInOnOverview(page, TEST_USER_A);

    await page.goto('/writing');
    const editor = page.getByTestId('essay-editor-textarea');
    await expect(editor).toBeEnabled();
    await page.getByTestId('radio-task1').check();
    await page.locator('input[name="writing_module"][value="general"]').check();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt1-community-letter-02',
    );
    const task1Draft =
      'synthetic_input; not an accuracy measurement. R05 Task 1 General community letter draft.';
    await editor.fill(task1Draft);
    await expect(page.getByTestId('draft-save-status')).toContainText(
      /Đã lưu trên thiết bị|Saved/i,
    );

    await page.goto('/writing/task2');
    await expect(editor).toBeEnabled();
    await page.getByTestId('prompt-select').selectOption('wt2-remote-work-02');
    const task2Draft =
      'synthetic_input; not an accuracy measurement. R05 Task 2 Remote Work essay draft.';
    await editor.fill(task2Draft);
    await expect(page.getByTestId('draft-save-status')).toContainText(
      /Đã lưu trên thiết bị|Saved/i,
    );

    await page.locator('.desktop-rail nav a[href="/"]').click();
    await expect(
      page.getByTestId('resume-draft-task1-wt1-community-letter-02'),
    ).toBeVisible();
    await expect(
      page.getByTestId('resume-draft-task2-wt2-remote-work-02'),
    ).toBeVisible();

    // Resume Task 1
    await page
      .getByTestId('resume-draft-task1-wt1-community-letter-02')
      .click();
    await page.waitForURL('**/writing**');
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('radio-task1')).toBeChecked({
      timeout: 5000,
    });
    await expect(
      page.locator('input[name="writing_module"][value="general"]'),
    ).toBeChecked({ timeout: 5000 });
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt1-community-letter-02',
      { timeout: 5000 },
    );
    await expect(editor).toHaveValue(task1Draft, { timeout: 5000 });

    // Return to Overview and resume Task 2
    await page.locator('.desktop-rail nav a[href="/"]').click();
    await expect(
      page.getByTestId('resume-draft-task2-wt2-remote-work-02'),
    ).toBeVisible();
    await page.getByTestId('resume-draft-task2-wt2-remote-work-02').click();
    await page.waitForURL('**/writing/task2**');
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-remote-work-02',
      { timeout: 5000 },
    );
    await expect(editor).toHaveValue(task2Draft, { timeout: 5000 });
  });

  test('R06: Reload after resume preserves task, module, prompt-select, mode, and exact draft text across full page reloads', async ({
    page,
  }) => {
    await installResumeStubApi(page, null);
    await signInOnOverview(page, TEST_USER_A);

    await page.goto('/writing/task2');
    const editor = page.getByTestId('essay-editor-textarea');
    await expect(editor).toBeEnabled();
    await page.getByTestId('prompt-select').selectOption('wt2-remote-work-02');
    await page.getByTestId('mode-radio-advanced').check();
    const task2ReloadDraft =
      'synthetic_input; not an accuracy measurement. R06 Task 2 Remote Work draft surviving reload.';
    await editor.fill(task2ReloadDraft);
    await expect(page.getByTestId('draft-save-status')).toContainText(
      /Đã lưu trên thiết bị|Saved/i,
    );

    await page.goto('/writing');
    await expect(editor).toBeEnabled();
    await page.getByTestId('radio-task1').check();
    await page.locator('input[name="writing_module"][value="general"]').check();
    const task1ReloadDraft =
      'synthetic_input; not an accuracy measurement. R06 Task 1 General letter surviving reload.';
    await editor.fill(task1ReloadDraft);
    await expect(page.getByTestId('draft-save-status')).toContainText(
      /Đã lưu trên thiết bị|Saved/i,
    );

    // 1. Resume wt2-remote-work-02 then reload
    await page.goto('/');
    await expect(
      page.getByTestId('resume-draft-task2-wt2-remote-work-02'),
    ).toBeVisible();
    await page.getByTestId('resume-draft-task2-wt2-remote-work-02').click();
    await page.waitForURL('**/writing/task2**');
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-remote-work-02',
      { timeout: 5000 },
    );
    await expect(page.getByTestId('mode-radio-advanced')).toBeChecked({
      timeout: 5000,
    });
    await expect(editor).toHaveValue(task2ReloadDraft, { timeout: 5000 });

    await page.reload();
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-remote-work-02',
      { timeout: 5000 },
    );
    await expect(page.getByTestId('mode-radio-advanced')).toBeChecked({
      timeout: 5000,
    });
    await expect(editor).toHaveValue(task2ReloadDraft, { timeout: 5000 });

    // 2. Resume Task 1 wt1-community-letter-02 then reload
    await page.goto('/');
    await expect(
      page.getByTestId('resume-draft-task1-wt1-community-letter-02'),
    ).toBeVisible();
    await page
      .getByTestId('resume-draft-task1-wt1-community-letter-02')
      .click();
    await page.waitForURL('**/writing**');
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('radio-task1')).toBeChecked({
      timeout: 5000,
    });
    await expect(
      page.locator('input[name="writing_module"][value="general"]'),
    ).toBeChecked({ timeout: 5000 });
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt1-community-letter-02',
      { timeout: 5000 },
    );
    await expect(editor).toHaveValue(task1ReloadDraft, { timeout: 5000 });

    await page.reload();
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('radio-task1')).toBeChecked({
      timeout: 5000,
    });
    await expect(
      page.locator('input[name="writing_module"][value="general"]'),
    ).toBeChecked({ timeout: 5000 });
    await expect(page.getByTestId('mode-radio-daily')).toBeChecked({
      timeout: 5000,
    });
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt1-community-letter-02',
      { timeout: 5000 },
    );
    await expect(editor).toHaveValue(task1ReloadDraft, { timeout: 5000 });
  });

  test('R07: Direct URL navigation hydrates exact task, module, prompt, mode, and draft with zero writes to default task2/wt2-urban-transit-01', async ({
    page,
  }) => {
    await page.addInitScript(() => {
      const writes: string[] = [];
      (window as unknown as { __draftWrites: string[] }).__draftWrites = writes;
      const origSetItem = Storage.prototype.setItem;
      Storage.prototype.setItem = function (key: string, value: string) {
        if (key.startsWith('ielts_ai_lab:v1:draft:')) {
          writes.push(key);
        }
        return origSetItem.call(this, key, value);
      };
    });

    await installResumeStubApi(page, TEST_USER_A);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/');
    await expect(page.getByTestId('overview-signed-in-panel')).toBeVisible();

    const task1Text =
      'synthetic_input; not an accuracy measurement. R07 seeded Task 1 General community letter.';
    const task2Text =
      'synthetic_input; not an accuracy measurement. R07 seeded Task 2 General remote work advanced.';

    await page.evaluate(
      ({ uid, kTask1, kTask2, pTask1, pTask2, aTask1, aTask2 }) => {
        const now = Date.now();
        const ttl = 12 * 60 * 60 * 1000;
        localStorage.setItem(
          kTask1,
          JSON.stringify({
            version: 1,
            userId: uid,
            skill: 'writing',
            task: 'task1',
            promptId: 'wt1-community-letter-02',
            mode: 'daily',
            module: 'general',
            promptText: pTask1,
            answerText: aTask1,
            status: 'saved_local',
            startedAtMs: now - 5000,
            elapsedBeforePauseMs: 0,
            updatedAtMs: now,
            expiresAtMs: now + ttl,
            submissionId: null,
            assessmentId: null,
            jobId: null,
          }),
        );
        localStorage.setItem(
          kTask2,
          JSON.stringify({
            version: 1,
            userId: uid,
            skill: 'writing',
            task: 'task2',
            promptId: 'wt2-remote-work-02',
            mode: 'advanced',
            module: 'general',
            promptText: pTask2,
            answerText: aTask2,
            status: 'saved_local',
            startedAtMs: now - 5000,
            elapsedBeforePauseMs: 0,
            updatedAtMs: now,
            expiresAtMs: now + ttl,
            submissionId: null,
            assessmentId: null,
            jobId: null,
          }),
        );
        (window as unknown as { __draftWrites: string[] }).__draftWrites.length =
          0;
      },
      {
        uid: TEST_USER_A.user_id,
        kTask1: buildDraftKey(
          TEST_USER_A.user_id,
          'task1',
          'wt1-community-letter-02',
        ),
        kTask2: buildDraftKey(
          TEST_USER_A.user_id,
          'task2',
          'wt2-remote-work-02',
        ),
        pTask1: PROMPT_TEXTS['wt1-community-letter-02'],
        pTask2: PROMPT_TEXTS['wt2-remote-work-02'],
        aTask1: task1Text,
        aTask2: task2Text,
      },
    );

    const defaultUrbanKey = buildDraftKey(
      TEST_USER_A.user_id,
      'task2',
      'wt2-urban-transit-01',
    );
    const editor = page.getByTestId('essay-editor-textarea');

    // 1. Direct goto Task 1 General URL
    await page.goto(
      '/writing?task=task1&module=general&prompt=wt1-community-letter-02&mode=daily',
    );
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('radio-task1')).toBeChecked({
      timeout: 5000,
    });
    await expect(
      page.locator('input[name="writing_module"][value="general"]'),
    ).toBeChecked({ timeout: 5000 });
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt1-community-letter-02',
      { timeout: 5000 },
    );
    await expect(page.getByTestId('mode-radio-daily')).toBeChecked({
      timeout: 5000,
    });
    await expect(editor).toHaveValue(task1Text, { timeout: 5000 });

    const writesAfterTask1 = await page.evaluate(() => ({
      writes: (window as unknown as { __draftWrites: string[] }).__draftWrites,
      urbanVal: localStorage.getItem(
        'ielts_ai_lab:v1:draft:01939b10-4a00-7000-8000-000000000071:writing:task2:wt2-urban-transit-01',
      ),
    }));
    expect(writesAfterTask1.writes).not.toContain(defaultUrbanKey);
    expect(writesAfterTask1.urbanVal).toBeNull();

    // 2. Direct goto Task 2 General advanced URL
    await page.goto(
      '/writing/task2?task=task2&module=general&prompt=wt2-remote-work-02&mode=advanced',
    );
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-remote-work-02',
      { timeout: 5000 },
    );
    await expect(page.getByTestId('mode-radio-advanced')).toBeChecked({
      timeout: 5000,
    });
    await expect(editor).toHaveValue(task2Text, { timeout: 5000 });

    const writesAfterTask2 = await page.evaluate(() => ({
      writes: (window as unknown as { __draftWrites: string[] }).__draftWrites,
      urbanVal: localStorage.getItem(
        'ielts_ai_lab:v1:draft:01939b10-4a00-7000-8000-000000000071:writing:task2:wt2-urban-transit-01',
      ),
    }));
    expect(writesAfterTask2.writes).not.toContain(defaultUrbanKey);
    expect(writesAfterTask2.urbanVal).toBeNull();
  });

  test('R08: Browser Back and Forward navigation restores accurate task, prompt, mode, and draft context at each history entry', async ({
    page,
  }) => {
    await installResumeStubApi(page, TEST_USER_A);
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/');
    await expect(page.getByTestId('overview-signed-in-panel')).toBeVisible();

    const draftTask1 =
      'synthetic_input; not an accuracy measurement. R08 history step 1 Task 1 community letter.';
    const draftUrban =
      'synthetic_input; not an accuracy measurement. R08 history step 2 Task 2 urban transit.';
    const draftRemote =
      'synthetic_input; not an accuracy measurement. R08 history step 3 Task 2 remote work.';

    await page.evaluate(
      ({ uid, entries }) => {
        const now = Date.now();
        const ttl = 12 * 60 * 60 * 1000;
        entries.forEach((e, idx) => {
          localStorage.setItem(
            e.key,
            JSON.stringify({
              version: 1,
              userId: uid,
              skill: 'writing',
              task: e.task,
              promptId: e.promptId,
              mode: e.mode,
              module: e.module,
              promptText: e.promptText,
              answerText: e.answerText,
              status: 'saved_local',
              startedAtMs: now - 6000,
              elapsedBeforePauseMs: 0,
              updatedAtMs: now + idx,
              expiresAtMs: now + ttl,
              submissionId: null,
              assessmentId: null,
              jobId: null,
            }),
          );
        });
      },
      {
        uid: TEST_USER_A.user_id,
        entries: [
          {
            key: buildDraftKey(
              TEST_USER_A.user_id,
              'task1',
              'wt1-community-letter-02',
            ),
            task: 'task1',
            promptId: 'wt1-community-letter-02',
            mode: 'daily',
            module: 'general',
            promptText: PROMPT_TEXTS['wt1-community-letter-02'],
            answerText: draftTask1,
          },
          {
            key: buildDraftKey(
              TEST_USER_A.user_id,
              'task2',
              'wt2-urban-transit-01',
            ),
            task: 'task2',
            promptId: 'wt2-urban-transit-01',
            mode: 'daily',
            module: 'academic',
            promptText: PROMPT_TEXTS['wt2-urban-transit-01'],
            answerText: draftUrban,
          },
          {
            key: buildDraftKey(
              TEST_USER_A.user_id,
              'task2',
              'wt2-remote-work-02',
            ),
            task: 'task2',
            promptId: 'wt2-remote-work-02',
            mode: 'advanced',
            module: 'general',
            promptText: PROMPT_TEXTS['wt2-remote-work-02'],
            answerText: draftRemote,
          },
        ],
      },
    );

    const editor = page.getByTestId('essay-editor-textarea');

    // History Entry A: Resumed Task 1 General URL
    await page.goto(
      '/writing?task=task1&module=general&prompt=wt1-community-letter-02&mode=daily',
    );
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('radio-task1')).toBeChecked({
      timeout: 5000,
    });
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt1-community-letter-02',
      { timeout: 5000 },
    );
    await expect(editor).toHaveValue(draftTask1, { timeout: 5000 });

    // History Entry B: /writing/task2 prompt query 1 (wt2-urban-transit-01)
    await page.goto(
      '/writing/task2?task=task2&module=academic&prompt=wt2-urban-transit-01&mode=daily',
    );
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-urban-transit-01',
      { timeout: 5000 },
    );
    await expect(page.getByTestId('mode-radio-daily')).toBeChecked({
      timeout: 5000,
    });
    await expect(editor).toHaveValue(draftUrban, { timeout: 5000 });

    // History Entry C: /writing/task2 prompt query 2 (wt2-remote-work-02)
    await page.goto(
      '/writing/task2?task=task2&module=general&prompt=wt2-remote-work-02&mode=advanced',
    );
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-remote-work-02',
      { timeout: 5000 },
    );
    await expect(page.getByTestId('mode-radio-advanced')).toBeChecked({
      timeout: 5000,
    });
    await expect(editor).toHaveValue(draftRemote, { timeout: 5000 });

    // Back C -> B (same pathname /writing/task2, different prompt query)
    await page.goBack();
    await expect(page).toHaveURL(/prompt=wt2-urban-transit-01/);
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-urban-transit-01',
      { timeout: 5000 },
    );
    await expect(page.getByTestId('mode-radio-daily')).toBeChecked({
      timeout: 5000,
    });
    await expect(editor).toHaveValue(draftUrban, { timeout: 5000 });

    // Back B -> A (cross-route back to Task 1 /writing)
    await page.goBack();
    await expect(page).toHaveURL(/prompt=wt1-community-letter-02/);
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('radio-task1')).toBeChecked({
      timeout: 5000,
    });
    await expect(
      page.locator('input[name="writing_module"][value="general"]'),
    ).toBeChecked({ timeout: 5000 });
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt1-community-letter-02',
      { timeout: 5000 },
    );
    await expect(editor).toHaveValue(draftTask1, { timeout: 5000 });

    // Forward A -> B
    await page.goForward();
    await expect(page).toHaveURL(/prompt=wt2-urban-transit-01/);
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-urban-transit-01',
      { timeout: 5000 },
    );
    await expect(editor).toHaveValue(draftUrban, { timeout: 5000 });

    // Forward B -> C
    await page.goForward();
    await expect(page).toHaveURL(/prompt=wt2-remote-work-02/);
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-remote-work-02',
      { timeout: 5000 },
    );
    await expect(page.getByTestId('mode-radio-advanced')).toBeChecked({
      timeout: 5000,
    });
    await expect(editor).toHaveValue(draftRemote, { timeout: 5000 });
  });

  test('R09: Invalid prompt ID and inconsistent task/module/prompt URLs fail closed with invalid-destination-alert, keep editor empty and disabled, protect saved default draft, and recover on reset', async ({
    page,
  }) => {
    await installResumeStubApi(page, null);
    await signInOnOverview(page, TEST_USER_A);

    // Save PROTECTED_DEFAULT_DRAFT on default wt2-urban-transit-01
    await page.goto('/writing/task2');
    const editor = page.getByTestId('essay-editor-textarea');
    await expect(editor).toBeEnabled();
    await editor.fill('PROTECTED_DEFAULT_DRAFT');
    await expect(page.getByTestId('draft-save-status')).toContainText(
      /Đã lưu trên thiết bị|Saved/i,
    );

    const defaultUrbanKey = buildDraftKey(
      TEST_USER_A.user_id,
      'task2',
      'wt2-urban-transit-01',
    );

    // 1. Nonexistent prompt ID on /writing/task2
    await page.goto('/writing/task2?prompt=nonexistent-prompt-999');
    await expect(page.getByTestId('session-hydration-notice')).toHaveCount(0);

    const alertBanner = page.getByTestId('invalid-destination-alert');
    await expect(alertBanner).toBeVisible({ timeout: 5000 });
    await expect(alertBanner).toHaveAttribute('role', 'alert');
    await expect(editor).toHaveValue('');
    await expect(editor).toBeDisabled();
    await expect(page.getByTestId('submit-essay-button')).toBeDisabled();
    await expect(page.getByTestId('clear-draft-button')).toBeDisabled();
    await expect(page.getByTestId('load-raw-txt-input')).toBeDisabled();

    const resetBtn = page.getByTestId('reset-valid-destination-button');
    await expect(resetBtn).toBeVisible();
    const describedByValid = await resetBtn.evaluate((el) => {
      const attr = el.getAttribute('aria-describedby') ?? '';
      const ids = attr.trim().split(/\s+/).filter(Boolean);
      return (
        ids.length > 0 && ids.every((id) => Boolean(document.getElementById(id)))
      );
    });
    expect(describedByValid).toBe(true);
    const alertText = (await alertBanner.textContent()) ?? '';
    expect(alertText.includes('\u2014')).toBe(false);

    const protectedStillIntact1 = await page.evaluate(
      (k) => localStorage.getItem(k),
      defaultUrbanKey,
    );
    expect(protectedStillIntact1).toContain('PROTECTED_DEFAULT_DRAFT');

    // Recovery via reset-valid-destination-button restores PROTECTED_DEFAULT_DRAFT intact
    await resetBtn.click();
    await expect(alertBanner).toHaveCount(0);
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-urban-transit-01',
    );
    await expect(editor).toBeEnabled();
    await expect(editor).toHaveValue('PROTECTED_DEFAULT_DRAFT');

    // 2. Inconsistent task=task1 paired with a task2 prompt (wt2-remote-work-02)
    await page.goto('/writing?task=task1&prompt=wt2-remote-work-02');
    await expect(page.getByTestId('session-hydration-notice')).toHaveCount(0);
    await expect(alertBanner).toBeVisible({ timeout: 5000 });
    await expect(alertBanner).toHaveAttribute('role', 'alert');
    await expect(editor).toHaveValue('');
    await expect(editor).toBeDisabled();
    await expect(page.getByTestId('submit-essay-button')).toBeDisabled();
    await expect(page.getByTestId('clear-draft-button')).toBeDisabled();
    await expect(page.getByTestId('load-raw-txt-input')).toBeDisabled();

    // 3. Inconsistent module=academic paired with a general Task 1 prompt (wt1-community-letter-02)
    await page.goto(
      '/writing?task=task1&module=academic&prompt=wt1-community-letter-02',
    );
    await expect(page.getByTestId('session-hydration-notice')).toHaveCount(0);
    await expect(alertBanner).toBeVisible({ timeout: 5000 });
    await expect(alertBanner).toHaveAttribute('role', 'alert');
    await expect(editor).toHaveValue('');
    await expect(editor).toBeDisabled();
    await expect(page.getByTestId('submit-essay-button')).toBeDisabled();
    await expect(page.getByTestId('clear-draft-button')).toBeDisabled();
    await expect(page.getByTestId('load-raw-txt-input')).toBeDisabled();

    // Reset on /writing returns to default valid destination and restores PROTECTED_DEFAULT_DRAFT intact
    await page.getByTestId('reset-valid-destination-button').click();
    await expect(alertBanner).toHaveCount(0);
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-urban-transit-01',
    );
    await expect(editor).toHaveValue('PROTECTED_DEFAULT_DRAFT');
  });

  test('R10: Account switching isolation prevents User A saved drafts from appearing on User B Overview or leaking via direct User A resume URLs', async ({
    page,
  }) => {
    await installResumeStubApi(page, null);
    await signInOnOverview(page, TEST_USER_A);

    const editor = page.getByTestId('essay-editor-textarea');

    // User A saves Task 2 non-default draft
    await page.goto('/writing/task2');
    await expect(editor).toBeEnabled();
    await page.getByTestId('prompt-select').selectOption('wt2-remote-work-02');
    const userATask2Secret =
      'synthetic_input; not an accuracy measurement. R10 User A secret Task 2 remote work draft.';
    await editor.fill(userATask2Secret);
    await expect(page.getByTestId('draft-save-status')).toContainText(
      /Đã lưu trên thiết bị|Saved/i,
    );

    // User A saves Task 1 Academic draft
    await page.goto('/writing');
    await expect(editor).toBeEnabled();
    await page.getByTestId('radio-task1').check();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt1-municipal-water-01',
    );
    const userATask1Secret =
      'synthetic_input; not an accuracy measurement. R10 User A secret Task 1 water summary.';
    await editor.fill(userATask1Secret);
    await expect(page.getByTestId('draft-save-status')).toContainText(
      /Đã lưu trên thiết bị|Saved/i,
    );

    // Return to Overview, verify User A has 2 active drafts, then sign out
    await page.locator('.desktop-rail nav a[href="/"]').click();
    await expect(page.getByTestId('user-active-drafts')).toBeVisible();
    await page.getByTestId('overview-logout-button').click();
    await expect(page.getByTestId('guest-session-card')).toBeVisible();
    await expect(page.getByTestId('login-email-input')).toBeVisible();

    // Sign in as User B
    await page.getByTestId('login-email-input').fill(TEST_USER_B.email);
    await page
      .getByTestId('login-password-input')
      .fill('InviteOnly-UserB-Pass-2026!');
    await page.getByTestId('login-submit-button').click();
    await expect(page.getByTestId('signed-in-email')).toHaveText(
      TEST_USER_B.email,
    );
    await expect(page.getByTestId('user-active-drafts')).toHaveCount(0);

    // Also seed User A scoped draft records into localStorage while User B is active to prove strict userId scope isolation beyond logout wipe
    await page.evaluate(
      ({ uidA, kA2, kA1, pA2, pA1, aA2, aA1 }) => {
        const now = Date.now();
        const ttl = 12 * 60 * 60 * 1000;
        localStorage.setItem(
          kA2,
          JSON.stringify({
            version: 1,
            userId: uidA,
            skill: 'writing',
            task: 'task2',
            promptId: 'wt2-remote-work-02',
            mode: 'daily',
            module: 'general',
            promptText: pA2,
            answerText: aA2,
            status: 'saved_local',
            startedAtMs: now - 5000,
            elapsedBeforePauseMs: 0,
            updatedAtMs: now,
            expiresAtMs: now + ttl,
            submissionId: null,
            assessmentId: null,
            jobId: null,
          }),
        );
        localStorage.setItem(
          kA1,
          JSON.stringify({
            version: 1,
            userId: uidA,
            skill: 'writing',
            task: 'task1',
            promptId: 'wt1-municipal-water-01',
            mode: 'daily',
            module: 'academic',
            promptText: pA1,
            answerText: aA1,
            status: 'saved_local',
            startedAtMs: now - 5000,
            elapsedBeforePauseMs: 0,
            updatedAtMs: now,
            expiresAtMs: now + ttl,
            submissionId: null,
            assessmentId: null,
            jobId: null,
          }),
        );
      },
      {
        uidA: TEST_USER_A.user_id,
        kA2: buildDraftKey(
          TEST_USER_A.user_id,
          'task2',
          'wt2-remote-work-02',
        ),
        kA1: buildDraftKey(
          TEST_USER_A.user_id,
          'task1',
          'wt1-municipal-water-01',
        ),
        pA2: PROMPT_TEXTS['wt2-remote-work-02'],
        pA1: PROMPT_TEXTS['wt1-municipal-water-01'],
        aA2: userATask2Secret,
        aA1: userATask1Secret,
      },
    );

    await page.reload();
    await expect(page.getByTestId('signed-in-email')).toHaveText(
      TEST_USER_B.email,
    );
    await expect(page.getByTestId('user-active-drafts')).toHaveCount(0);

    // Direct navigation as User B to User A's Task 2 resume URL -> resolves destination prompt with empty editor ("")
    await page.goto(
      '/writing/task2?task=task2&module=general&prompt=wt2-remote-work-02&mode=daily',
    );
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt2-remote-work-02',
      { timeout: 5000 },
    );
    await expect(editor).toHaveValue('');

    // Direct navigation as User B to User A's Task 1 resume URL -> resolves Task 1 destination prompt with empty editor ("")
    await page.goto(
      '/writing?task=task1&module=academic&prompt=wt1-municipal-water-01&mode=daily',
    );
    await expect(editor).toBeEnabled();
    await expect(page.getByTestId('radio-task1')).toBeChecked({
      timeout: 5000,
    });
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt1-municipal-water-01',
      { timeout: 5000 },
    );
    await expect(editor).toHaveValue('');
  });
});
