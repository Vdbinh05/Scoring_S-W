import { expect, test, type Page } from '@playwright/test';

async function signIn(page: Page) {
  await page.goto('/login');
  await page.getByTestId('login-email-input').fill('minh.anh@lumiband.local');
  await page.getByTestId('login-password-input').fill('LumiBand-Demo-2026!');
  await page.getByTestId('login-submit-button').click();
  await expect(page.getByTestId('overview-signed-in-panel')).toBeVisible();
}

test('FE24 keeps the draft and supplies backup when submission storage fails', async ({ page }) => {
  await signIn(page);
  await page.goto('/writing/editor?task=task2&module=academic&prompt=wt2-urban-transit-01');
  const essay = 'Synthetic learner evidence for a storage recovery check.';
  const editor = page.getByTestId('essay-editor-textarea');
  await editor.fill(essay);
  await expect(page.getByTestId('draft-save-status')).toContainText('Đã lưu trên thiết bị');
  const consent = page.getByTestId('writing-consent-text-checkbox');
  if (!(await consent.isChecked())) await consent.check();
  await page.evaluate(() => {
    Object.defineProperty(window, '__LUMIBAND_INJECT_STORAGE_FAIL', { value: true, configurable: true });
  });
  await page.getByTestId('submit-essay-button').click();
  const error = page.getByTestId('writing-submit-error-alert');
  await expect(error).toContainText('Chưa xác minh được trạng thái lưu');
  await expect(editor).toHaveValue(essay);
  const pipelineCount = await page.evaluate(() => Object.keys(localStorage)
    .filter((key) => key.includes(':pipelines:v4:')).length);
  expect(pipelineCount).toBe(0);
  const download = page.waitForEvent('download');
  await error.getByRole('button', { name: 'Tải bản sao .txt' }).click();
  expect((await download).suggestedFilename()).toMatch(/\.txt$/);
  await page.evaluate(() => Reflect.deleteProperty(window, '__LUMIBAND_INJECT_STORAGE_FAIL'));
  await error.getByRole('button', { name: 'Thử lưu lại và nộp' }).click();
  await expect(page.getByTestId('immutable-annotated-essay')).toContainText(essay);
});

test('FE24 binds delayed media completion to the original Full Speaking Part', async ({ page }) => {
  await signIn(page);
  await page.goto('/speaking/mock');
  const part1 = page.getByTestId('full-speaking-slot-part1');
  const part2 = page.getByTestId('full-speaking-slot-part2');
  // Synthetic four-second fixture recording. Hold IDB open completion to make the Part change deterministic.
  await page.evaluate(() => {
    const open = indexedDB.open.bind(indexedDB);
    Object.defineProperty(indexedDB, 'open', {
      configurable: true,
      value: (...args: Parameters<typeof open>) => {
        const request = open(...args);
        const delay = Object.getOwnPropertyDescriptor(IDBRequest.prototype, 'onsuccess')!;
        Object.defineProperty(request, 'onsuccess', {
          set(callback: EventListener) {
            delay.set!.call(request, (event: Event) => setTimeout(() => callback.call(request, event), 350));
          },
        });
        return request;
      },
    });
  });
  await page.getByTestId('record-demo-wav-part1').click();
  await part2.click();
  await expect(part1).not.toContainText('Chưa thu');
  await expect(part2).toContainText('Chưa thu');
  await page.reload();
  await expect(part1).not.toContainText('Chưa thu');
  await expect(part2).toContainText('Chưa thu');
});
