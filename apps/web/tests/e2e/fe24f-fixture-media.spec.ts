import { expect, test, type Page } from '@playwright/test';

async function signIn(page: Page) {
  await page.goto('/login');
  await page.getByTestId('login-email-input').fill('minh.anh@lumiband.local');
  await page.getByTestId('login-password-input').fill('LumiBand-Demo-2026!');
  await page.getByTestId('login-submit-button').click();
  await expect(page.getByTestId('overview-signed-in-panel')).toBeVisible();
}

for (const fault of ['disabled', 'open', 'abort', 'quota'] as const) {
  test(`FE24F keeps audio recoverable in the view when IndexedDB ${fault} fails`, async ({ page }) => {
    await signIn(page);
    await page.goto('/speaking/mock');
    await expect(page.getByTestId('record-demo-wav-part1')).toBeEnabled();
    await page.evaluate((scenario) => {
      if (scenario === 'disabled') {
        Object.defineProperty(window, 'indexedDB', { value: undefined });
        return;
      }
      if (scenario === 'open') {
        IDBFactory.prototype.open = () => { throw new DOMException('Synthetic open fault', 'SecurityError'); };
        return;
      }
      const original = IDBObjectStore.prototype.put;
      IDBObjectStore.prototype.put = function (value, key) {
        if (scenario === 'quota') throw new DOMException('Synthetic quota fault', 'QuotaExceededError');
        const request = original.call(this, value, key);
        this.transaction.abort();
        return request;
      };
    }, fault);
    await page.getByTestId('record-demo-wav-part1').click();
    await expect(page.getByText('Bản thu chỉ còn trên trang này.', { exact: false })).toBeVisible();
    await expect(page.getByTestId('full-speaking-slot-part1')).toContainText('Chưa thu');
    const wait = page.waitForEvent('download');
    await page.getByRole('link', { name: 'Tải bản sao âm thanh' }).click();
    expect((await wait).suggestedFilename()).toMatch(/\.wav$/);
    await page.getByTestId('full-speaking-submit-button').click();
    await expect(page.getByTestId('full-speaking-rejected-banner')).toContainText('PART1');
  });
}

for (const fault of ['missing', 'corrupt'] as const) {
  test(`FE24F refuses a ${fault} persisted recording after reload`, async ({ page }) => {
    await signIn(page);
    await page.goto('/speaking/mock');
    await page.getByTestId('record-demo-wav-part1').click();
    await expect(page.getByTestId('full-speaking-slot-part1')).toContainText('Đã lưu');
    await page.evaluate(async (scenario) => {
      const db = await new Promise<IDBDatabase>((resolve, reject) => {
        const request = indexedDB.open('lumiband_v3_media_store');
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
      try {
        await new Promise<void>((resolve, reject) => {
          const tx = db.transaction('audio_blobs', 'readwrite');
          const cursor = tx.objectStore('audio_blobs').openCursor();
          cursor.onsuccess = () => {
            const entry = cursor.result;
            if (!entry) return;
            if (scenario === 'missing') entry.delete();
            else entry.update({ ...entry.value, blob: new Blob(['synthetic corrupt payload']) });
            entry.continue();
          };
          tx.oncomplete = () => resolve();
          tx.onerror = () => reject(tx.error);
        });
      } finally {
        db.close();
      }
    }, fault);
    await page.reload();
    await expect(page.getByTestId('full-speaking-slot-part1')).toContainText('Chưa thu');
    await expect(page.getByTestId('full-speaking-slot-part1')).toContainText('Không tìm thấy bản thu');
  });
}

test('FE24F disables submission on a browser without Web Locks and keeps the editor text', async ({ page }) => {
  await signIn(page);
  await page.goto('/writing/editor?task=task2&module=academic&prompt=wt2-urban-transit-01');
  expect(await page.evaluate(() => window.isSecureContext)).toBe(true);
  const editor = page.getByTestId('essay-editor-textarea');
  await editor.fill('Synthetic draft remains recoverable when safe synchronization is unavailable.');
  const consent = page.getByTestId('writing-consent-text-checkbox');
  if (!(await consent.isChecked())) await consent.check();
  await page.evaluate(() => Object.defineProperty(navigator, 'locks', { value: undefined }));
  await page.getByTestId('submit-essay-button').click();
  await expect(page.getByTestId('writing-submit-error-alert')).toContainText('HTTPS hoặc localhost');
  await expect(editor).toHaveValue(/Synthetic draft/);
  expect(await page.evaluate(() => Object.keys(localStorage).filter((key) => key.includes(':pipelines:v4:')).length)).toBe(0);
});

test('FE24F ordinary HTTP origin is not a secure Web Locks context', async ({ page }) => {
  const syntheticLanOrigin = 'http://192.0.2.123/';
  await page.route(syntheticLanOrigin, (route) => route.fulfill({
    contentType: 'text/html',
    body: '<!doctype html><title>Offline browser context probe</title><h1>Secure context check</h1>',
  }));
  await page.goto(syntheticLanOrigin);
  expect(await page.evaluate(() => ({ secure: window.isSecureContext, webLocks: Boolean(navigator.locks) }))).toEqual({
    secure: false, webLocks: false,
  });
});

test('FE24F only one tab can establish and save a competing Full Speaking exam', async ({ page, context }) => {
  await signIn(page);
  const other = await context.newPage();
  await Promise.all([page.goto('/speaking/mock'), other.goto('/speaking/mock')]);
  await expect(page.getByTestId('record-demo-wav-part1')).toBeEnabled();
  await expect(other.getByTestId('record-demo-wav-part1')).toBeEnabled();
  await other.getByTestId('full-speaking-slot-part2').click();
  await Promise.all([
    page.getByTestId('record-demo-wav-part1').click(),
    other.getByTestId('record-demo-wav-part2').click(),
  ]);
  await expect.poll(async () => {
    const messages = await Promise.all([page, other].map((tab) =>
      tab.getByText(/Một thẻ khác đang (lưu bản thu|mở phiên luyện)/).isVisible()));
    return messages.filter(Boolean).length;
  }).toBe(1);
  await page.reload();
  await expect(page.locator('.part-slot.is-recorded')).toHaveCount(1);
});

test('FE24F reload during pending media persistence does not mark an uncommitted clip recorded', async ({ page }) => {
  await signIn(page);
  await page.goto('/speaking/mock');
  await expect(page.getByTestId('record-demo-wav-part1')).toBeEnabled();
  await page.evaluate(() => {
    const nativeOpen = indexedDB.open.bind(indexedDB);
    Object.defineProperty(indexedDB, 'open', {
      value: (...args: Parameters<typeof nativeOpen>) => {
        const request = nativeOpen(...args);
        const field = Object.getOwnPropertyDescriptor(IDBRequest.prototype, 'onsuccess')!;
        Object.defineProperty(request, 'onsuccess', {
          set(callback: EventListener) {
            field.set!.call(request, (event: Event) => {
              document.documentElement.dataset.idbPending = 'true';
              setTimeout(() => callback.call(request, event), 3_000);
            });
          },
        });
        return request;
      },
    });
  });
  await page.getByTestId('record-demo-wav-part1').click();
  await expect(page.locator('html')).toHaveAttribute('data-idb-pending', 'true');
  await page.reload();
  await expect(page.getByTestId('full-speaking-slot-part1')).toContainText('Chưa thu');
  await page.getByTestId('record-demo-wav-part1').click();
  await expect(page.getByTestId('full-speaking-slot-part1')).toContainText('Đã lưu');
});

test('FE24F stops a fake microphone when the learner explicitly leaves mid-recording', async ({ page }) => {
  await signIn(page);
  await page.goto('/speaking/practice');
  await page.evaluate(() => {
    const getMedia = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    const tracks: MediaStreamTrack[] = [];
    navigator.mediaDevices.getUserMedia = async (constraints) => {
      const stream = await getMedia(constraints);
      tracks.push(...stream.getTracks());
      return stream;
    };
    Object.defineProperty(window, '__activeSyntheticTracks', { value: () => tracks.filter((track) => track.readyState === 'live').length });
  });
  const tracks = () => page.evaluate(() => (window as unknown as { __activeSyntheticTracks(): number }).__activeSyntheticTracks());
  await page.getByTestId('mic-record-toggle-button').click();
  await expect.poll(tracks).toBe(1);
  await page.locator('.app-sidebar').getByRole('button', { name: 'Writing Studio' }).click();
  await expect(page.getByTestId('guard-stay-button')).toBeVisible();
  expect(await tracks()).toBe(1);
  await page.getByTestId('guard-discard-button').click();
  await expect(page).toHaveURL(/\/writing/);
  await expect.poll(tracks).toBe(0);
});

test('FE24F does not discard an audio write still pending when signing out', async ({ page }) => {
  await signIn(page);
  await page.goto('/speaking/mock');
  await expect(page.getByTestId('record-demo-wav-part1')).toBeEnabled();
  await page.evaluate(() => {
    const nativeOpen = indexedDB.open.bind(indexedDB);
    Object.defineProperty(indexedDB, 'open', {
      value: (...args: Parameters<typeof nativeOpen>) => {
        const request = nativeOpen(...args);
        const field = Object.getOwnPropertyDescriptor(IDBRequest.prototype, 'onsuccess')!;
        Object.defineProperty(request, 'onsuccess', {
          set(callback: EventListener) {
            field.set!.call(request, (event: Event) => {
              document.documentElement.dataset.idbPending = 'true';
              setTimeout(() => callback.call(request, event), 2_000);
            });
          },
        });
        return request;
      },
    });
  });
  await page.getByTestId('record-demo-wav-part1').click();
  await expect(page.locator('html')).toHaveAttribute('data-idb-pending', 'true');
  await page.locator('.app-sidebar').getByRole('button', { name: 'Đăng xuất', exact: true }).click();
  await expect(page.getByTestId('dirty-workspace-guard-dialog')).toBeVisible();
  await page.getByTestId('guard-save-proceed-button').click();
  await expect(page.getByTestId('dirty-workspace-guard-dialog')).toBeVisible();
  await expect(page.getByTestId('full-speaking-slot-part1')).toContainText('Đã lưu');
  await page.getByTestId('guard-save-proceed-button').click();
  await expect(page).toHaveURL(/\/login/);
  await signIn(page);
  await page.goto('/speaking/mock');
  await expect(page.getByTestId('full-speaking-slot-part1')).toContainText('Đã lưu');
});

test('FE24F sign-out prompts before discarding an active recording and releases its track', async ({ page }) => {
  await signIn(page);
  await page.goto('/speaking/practice');
  await page.evaluate(() => {
    const getMedia = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    const tracks: MediaStreamTrack[] = [];
    navigator.mediaDevices.getUserMedia = async (constraints) => {
      const stream = await getMedia(constraints);
      tracks.push(...stream.getTracks());
      return stream;
    };
    Object.defineProperty(window, '__fe24fLogoutTracks', { value: () => tracks.filter((track) => track.readyState === 'live').length });
  });
  const count = () => page.evaluate(() => (window as unknown as { __fe24fLogoutTracks(): number }).__fe24fLogoutTracks());
  await page.getByTestId('mic-record-toggle-button').click();
  await expect.poll(count).toBe(1);
  await page.locator('.app-sidebar').getByRole('button', { name: 'Đăng xuất', exact: true }).click();
  await expect(page.getByTestId('dirty-workspace-guard-dialog')).toBeVisible();
  await page.getByTestId('guard-save-proceed-button').click();
  await expect(page.getByTestId('dirty-workspace-guard-dialog')).toBeVisible();
  expect(await count()).toBe(1);
  await page.getByTestId('guard-discard-button').click();
  await expect(page).toHaveURL(/\/login/);
  await expect.poll(count).toBe(0);
});
