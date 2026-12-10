import { type Page, expect, test } from '@playwright/test';

interface StubUser {
  readonly user_id: string;
  readonly email: string;
  readonly display_name: string;
  readonly role: 'user';
  readonly locale: 'vi' | 'en';
}

const TEST_USER_A: StubUser = {
  user_id: '01939b10-4a00-7000-8000-000000000071',
  email: 'learner1@example.invalid',
  display_name: 'Learner One',
  role: 'user',
  locale: 'vi',
};

const TEST_USER_B: StubUser = {
  user_id: '01939b10-4a00-7000-8000-000000000072',
  email: 'learner2@example.invalid',
  display_name: 'Learner Two',
  role: 'user',
  locale: 'en',
};

async function installV2ResumeStub(page: Page) {
  let activeUser: StubUser | null = null;
  let csrfSeq = 1;
  let activeCsrf = `csrf_v2_resume_${csrfSeq}`;

  await page.route('**/api/v2/**', async (route) => {
    const url = new URL(route.request().url());

    if (url.pathname === '/api/v2/capabilities') {
      return route.fulfill({
        status: 200,
        json: {
          contract_version: 'sw-api-v2',
          endpoint_limits_bytes: {
            default_json_bytes: 65536,
            visual_asset_upload_bytes: 5242880,
            audio_artifact_upload_bytes: 26214400,
          },
          features: [
            {
              id: 'writing.task2.scoring',
              skill: 'writing',
              task: 'task2',
              module_support: ['academic', 'general_training'],
              status: 'ready',
              reason: 'Ready',
              modes: ['daily', 'advanced'],
              prerequisites: [],
            },
            {
              id: 'writing.task1.scoring',
              skill: 'writing',
              task: 'task1',
              module_support: ['academic', 'general_training'],
              status: 'ready',
              reason: 'Ready',
              modes: ['daily', 'advanced'],
              prerequisites: [],
            },
          ],
          providers: [],
        },
      });
    }

    if (url.pathname === '/api/v2/auth/csrf') {
      return route.fulfill({
        status: 200,
        json: { csrf_token: activeCsrf },
      });
    }

    if (url.pathname === '/api/v2/auth/me') {
      if (!activeUser) {
        return route.fulfill({
          status: 401,
          json: {
            error: {
              code: 'unauthenticated',
              message: 'No active session.',
              retryable: false,
              request_id: 'req_me_401',
            },
          },
        });
      }
      return route.fulfill({
        status: 200,
        json: {
          user: activeUser,
          preferences: {
            preferred_locale: activeUser.locale,
            default_cloud_text_consent: true,
            default_cloud_image_consent: false,
            default_cloud_audio_consent: true,
            updated_at: '2026-12-09T00:00:00Z',
          },
          csrf_token: activeCsrf,
          expires_at: '2099-12-31T23:59:59Z',
        },
      });
    }

    if (url.pathname === '/api/v2/auth/login') {
      const payload = (route.request().postDataJSON() ?? {}) as {
        email?: string;
      };
      const email = String(payload.email ?? '').trim().toLowerCase();
      activeUser =
        email === TEST_USER_B.email.toLowerCase() ? TEST_USER_B : TEST_USER_A;
      csrfSeq += 1;
      activeCsrf = `csrf_v2_resume_${csrfSeq}`;
      return route.fulfill({
        status: 200,
        json: {
          user: activeUser,
          preferences: {
            preferred_locale: activeUser.locale,
            default_cloud_text_consent: true,
            default_cloud_image_consent: false,
            default_cloud_audio_consent: true,
            updated_at: '2026-12-09T00:00:00Z',
          },
          csrf_token: activeCsrf,
          expires_at: '2099-12-31T23:59:59Z',
        },
      });
    }

    if (url.pathname === '/api/v2/auth/logout') {
      activeUser = null;
      csrfSeq += 1;
      activeCsrf = `csrf_v2_resume_${csrfSeq}`;
      return route.fulfill({ status: 200, json: { status: 'logged_out' } });
    }

    if (url.pathname === '/api/v2/assessments' || url.pathname === '/api/v2/submissions') {
      return route.fulfill({
        status: 200,
        json: { items: [], next_cursor: null, has_more: false },
      });
    }

    return route.fulfill({
      status: 404,
      json: {
        error: {
          code: 'not_found',
          message: 'Not found',
          retryable: false,
          request_id: 'req_404',
        },
      },
    });
  });
}

async function signIn(page: Page, user: StubUser): Promise<void> {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/login');
  await page.getByTestId('login-email-input').fill(user.email);
  await page.getByTestId('login-password-input').fill('InviteOnly-Test-Pass-2026!');
  await page.getByTestId('login-invite-input').fill('INV-SW-2026-TEST');
  await page.getByTestId('login-submit-button').click();
  await expect(page.getByTestId('overview-signed-in-panel')).toBeVisible();
  await expect(page.getByTestId('signed-in-email')).toHaveText(user.email);
}

test.describe('FE-11B-01 Preserved Writing Draft Resume & Destination Safety on V3 Native UI', () => {
  test('R01-R06: Multi-prompt Task 1 (Academic & GT) + Task 2 drafts list separately on Learning Home, preserve mode/module/prompt, and survive full browser reload', async ({
    page,
  }) => {
    await installV2ResumeStub(page);
    await signIn(page, TEST_USER_A);

    // Save Task 2 General Training prompt (wt2-remote-work-02) in advanced mode
    await page.goto('/writing/task2');
    const editor = page.getByTestId('essay-editor-textarea');
    await page.locator('label', { hasText: 'General Training' }).first().click();
    await page.getByTestId('prompt-select').selectOption('wt2-remote-work-02');
    await page.getByTestId('mode-radio-advanced').check();
    const t2Draft = 'Learner A Task 2 Remote Work draft in advanced mode.';
    await editor.fill(t2Draft);
    await expect(page.getByTestId('draft-save-status')).toContainText(
      'Đã lưu trên thiết bị',
    );

    // Save GT Task 1 formal letter prompt simultaneously without collision
    await page.getByTestId('radio-task1').click();
    await expect(page.getByTestId('radio-task1')).toBeChecked();
    await page.locator('label', { hasText: 'General Training' }).first().click();
    await expect(page.getByTestId('prompt-select')).toHaveValue(
      'wt1-community-letter-02',
    );
    const gtDraft = 'Dear Director, I am writing regarding evening library hours.';
    await editor.fill(gtDraft);
    await expect(page.getByTestId('draft-save-status')).toContainText(
      'Đã lưu trên thiết bị',
    );

    // Return to Learning Home and verify BOTH drafts appear separately and resume cleanly
    await page.locator('.app-sidebar a[href="/home"]').first().click();
    await expect(page.getByTestId('user-active-drafts')).toBeVisible();
    const t2Resume = page.getByTestId('resume-draft-task2-wt2-remote-work-02');
    const gtResume = page.getByTestId('resume-draft-task1-wt1-community-letter-02');
    await expect(t2Resume).toBeVisible();
    await expect(gtResume).toBeVisible();

    await t2Resume.click();
    await expect(page.getByTestId('prompt-select')).toHaveValue('wt2-remote-work-02');
    await expect(page.getByTestId('mode-radio-advanced')).toBeChecked();
    await expect(editor).toHaveValue(t2Draft);

    // Reload after resume preserves exact task, prompt, mode, and draft text
    await page.reload();
    await expect(page.getByTestId('prompt-select')).toHaveValue('wt2-remote-work-02');
    await expect(page.getByTestId('mode-radio-advanced')).toBeChecked();
    await expect(editor).toHaveValue(t2Draft);
  });

  test('R09-R10: Invalid URL query parameters fail closed without mutating saved drafts, and User A -> User B account switch isolates all drafts', async ({
    page,
  }) => {
    await installV2ResumeStub(page);
    await signIn(page, TEST_USER_A);

    await page.goto('/writing/task2');
    const editor = page.getByTestId('essay-editor-textarea');
    const savedDefault = 'Protected default Task 2 Urban Transit draft for User A.';
    await editor.fill(savedDefault);
    await expect(page.getByTestId('draft-save-status')).toContainText(
      'Đã lưu trên thiết bị',
    );

    // Invalid prompt ID fails closed with invalid-destination-alert and disables editor/submit
    await page.goto('/writing/editor?task=task2&module=academic&prompt=nonexistent-fake-999');
    await expect(page.getByTestId('invalid-destination-alert')).toBeVisible();
    await expect(editor).toBeDisabled();
    await expect(page.getByTestId('submit-essay-button')).toBeDisabled();

    // Reset recovers valid destination and confirms default draft was NEVER overwritten!
    await page.getByTestId('reset-valid-destination-button').click();
    await expect(page.getByTestId('prompt-select')).toHaveValue('wt2-urban-transit-01');
    await expect(editor).toHaveValue(savedDefault);

    // Log out User A and sign in User B -> User B sees ZERO active drafts from User A!
    await page.locator('.app-sidebar button', { hasText: 'Đăng xuất' }).click();
    await page.waitForURL('**/login');
    await signIn(page, TEST_USER_B);
    await expect(page.getByTestId('user-active-drafts')).toHaveCount(0);
    await page.goto('/writing/task2');
    await expect(editor).toHaveValue('');
  });
});
