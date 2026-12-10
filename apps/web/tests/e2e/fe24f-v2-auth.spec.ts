import { expect, test, type BrowserContext, type Page } from '@playwright/test';

const editorUrl = '/writing/editor?task=task2&module=academic&prompt=wt2-urban-transit-01';
const firstEmail = 'learner-a@example.invalid';
const secondEmail = 'learner-b@example.invalid';

async function installSessionStub(context: BrowserContext) {
  let active: string | null = null;
  let expiresAt = '2099-12-31T00:00:00Z';
  let count = 0;
  let pending: Promise<void> | null = null;
  const response = () => ({
    user: {
      user_id: active === firstEmail ? '01939b10-4a00-7000-8000-000000000071' : '01939b10-4a00-7000-8000-000000000072',
      email: active, display_name: active === firstEmail ? 'Learner A' : 'Learner B', role: 'user', locale: 'vi',
    },
    preferences: { preferred_locale: 'vi', default_cloud_text_consent: true, default_cloud_image_consent: false,
      default_cloud_audio_consent: false, updated_at: '2026-12-10T00:00:00Z' },
    csrf_token: 'synthetic-csrf', expires_at: expiresAt,
  });
  await context.route('**/api/v2/**', async (route) => {
    const { pathname } = new URL(route.request().url());
    if (pathname.endsWith('/auth/csrf')) return route.fulfill({ json: { csrf_token: 'synthetic-csrf' } });
    if (pathname.endsWith('/auth/login')) {
      count++;
      if (pending) await pending;
      active = (route.request().postDataJSON() as { email: string }).email;
      return route.fulfill({ json: response() });
    }
    if (pathname.endsWith('/auth/me') && active) return route.fulfill({ json: response() });
    if (pathname.endsWith('/auth/logout')) {
      active = null;
      return route.fulfill({ json: { status: 'logged_out' } });
    }
    if (pathname === '/api/v2/assessments') return route.fulfill({ json: { items: [], next_cursor: null, has_more: false } });
    return route.fulfill({ status: 401, json: { error: { code: 'unauthenticated', message: 'No session', retryable: false } } });
  });
  return {
    setExpiresAt: (time: string) => { expiresAt = time; },
    getLoginCount: () => count,
    holdLogin: () => {
      let release!: () => void;
      pending = new Promise<void>((resolve) => { release = resolve; });
      return () => { pending = null; release(); };
    },
  };
}

async function login(page: Page, email: string, wait = true) {
  await page.goto('/login');
  await page.getByTestId('login-email-input').fill(email);
  await page.getByTestId('login-password-input').fill('synthetic-valid-password');
  await page.getByTestId('login-submit-button').click();
  if (wait) await expect(page.getByTestId('signed-in-email')).toHaveText(email);
}

test('FE24F expires while editing and restores the original owner draft after reauthentication', async ({ page, context }) => {
  const stub = await installSessionStub(context);
  const now = new Date('2026-12-10T08:00:00Z');
  await page.clock.install({ time: now });
  stub.setExpiresAt(new Date(now.getTime() + 30_000).toISOString());
  await login(page, firstEmail);
  await page.goto(editorUrl);
  const editor = page.getByTestId('essay-editor-textarea');
  await editor.fill('Synthetic private writing owned by Learner A.');
  await expect(page.getByTestId('draft-save-status')).toContainText('Đã lưu');
  await page.clock.runFor(31_000);
  await expect(page.getByText('Bản nháp khách (Lưu trên thiết bị này)', { exact: false })).toBeVisible();
  await expect(editor).toHaveValue('');
  stub.setExpiresAt('2099-12-31T00:00:00Z');
  await login(page, secondEmail);
  await page.goto(editorUrl);
  await expect(editor).toHaveValue('');
  await login(page, firstEmail);
  await page.goto(editorUrl);
  await expect(editor).toHaveValue('Synthetic private writing owned by Learner A.');
});

test('FE24F keeps an unsaved draft backup visible only after reauthenticating its owner', async ({ page, context }) => {
  const stub = await installSessionStub(context);
  const now = new Date('2026-12-10T08:00:00Z');
  await page.clock.install({ time: now });
  stub.setExpiresAt(new Date(now.getTime() + 30_000).toISOString());
  await login(page, firstEmail);
  await page.goto(editorUrl);
  await page.evaluate(() => {
    const real = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) {
      if (key.includes(':draft:')) throw new DOMException('Synthetic quota fault', 'QuotaExceededError');
      return real.call(this, key, value);
    };
  });
  await page.getByTestId('essay-editor-textarea').fill('Synthetic backup not written to local storage.');
  await expect(page.getByTestId('download-txt-backup-button')).toBeVisible();
  await page.clock.runFor(31_000);
  await expect(page.getByText('Bản nháp khách (Lưu trên thiết bị này)', { exact: false })).toBeVisible();
  await expect(page.getByTestId('essay-editor-textarea')).toHaveValue('');
  stub.setExpiresAt('2099-12-31T00:00:00Z');
  // SPA navigation keeps the in-memory scoped safety copy available.
  await page.locator('header').getByRole('link', { name: 'Đăng nhập', exact: true }).click();
  await page.getByTestId('login-email-input').fill(firstEmail);
  await page.getByTestId('login-password-input').fill('synthetic-valid-password');
  await page.getByTestId('login-submit-button').click();
  const banner = page.getByTestId('interrupted-work-backup');
  await expect(banner).toBeVisible();
  const download = page.waitForEvent('download');
  await banner.getByRole('button', { name: /Tải bản sao/ }).click();
  expect((await download).suggestedFilename()).toMatch(/\.txt$/);
});

test('FE24F serializes simultaneous login POSTs across tabs', async ({ page, context }) => {
  const stub = await installSessionStub(context);
  const other = await context.newPage();
  await other.goto('/login');
  await other.getByTestId('login-email-input').fill(secondEmail);
  await other.getByTestId('login-password-input').fill('synthetic-valid-password');
  const release = stub.holdLogin();
  try {
    await login(page, firstEmail, false);
    await expect.poll(stub.getLoginCount).toBe(1);
    await other.getByTestId('login-submit-button').click();
    await expect(other.getByText(/Đang cập nhật phiên đăng nhập ở thẻ khác/)).toBeVisible();
    expect(stub.getLoginCount()).toBe(1);
  } finally {
    release();
  }
  await expect(page.getByTestId('signed-in-email')).toHaveText(firstEmail);
});
