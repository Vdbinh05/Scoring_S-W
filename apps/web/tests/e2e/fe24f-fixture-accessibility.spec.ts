import fs from 'node:fs';
import path from 'node:path';
import { expect, test, type Page } from '@playwright/test';

const editor = '/writing/editor?task=task2&module=academic&prompt=wt2-urban-transit-01';

async function signIn(page: Page) {
  await page.goto('/login');
  await page.getByTestId('login-email-input').fill('minh.anh@lumiband.local');
  await page.getByTestId('login-password-input').fill('LumiBand-Demo-2026!');
  await page.getByTestId('login-submit-button').click();
  await expect(page.getByTestId('overview-signed-in-panel')).toBeVisible();
}

test('FE24F keyboard controls, mobile dialog focus restoration, 200% reflow and reduced motion', async ({ page }, info) => {
  await signIn(page);
  await page.goto(editor);
  const separator = page.getByRole('separator');
  await separator.focus();
  await expect(separator).toBeFocused();
  const original = Number(await separator.getAttribute('aria-valuenow'));
  await separator.press('ArrowRight');
  await expect(separator).toHaveAttribute('aria-valuenow', String(original + 4));
  await separator.press('ArrowLeft');
  await expect(separator).toHaveAttribute('aria-valuenow', String(original));
  await page.setViewportSize({ width: 390, height: 844 });
  const menu = page.getByTestId('workbench-mobile-menu-button');
  await menu.focus();
  await menu.press('Enter');
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Tab');
  expect(await page.evaluate(() => Boolean(document.activeElement?.closest('dialog')))).toBe(true);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toBeHidden();
  await expect(menu).toBeFocused();

  await page.setViewportSize({ width: 640, height: 900 });
  await page.emulateMedia({ reducedMotion: 'reduce', colorScheme: 'dark' });
  await page.evaluate(() => { document.documentElement.style.zoom = '2'; });
  await expect(page.getByTestId('essay-editor-textarea')).toBeVisible();
  const zoom = await page.evaluate(() => ({
    viewport: window.innerWidth, content: document.documentElement.scrollWidth,
    reduced: matchMedia('(prefers-reduced-motion: reduce)').matches,
    fontScale: getComputedStyle(document.documentElement).zoom,
  }));
  expect(zoom.reduced).toBe(true);
  expect(zoom.fontScale).toBe('2');
  expect(zoom.content).toBeLessThanOrEqual(zoom.viewport + 1);
  await info.attach('zoom-200-mobile-editor', { body: await page.screenshot(), contentType: 'image/png' });
  if (process.env.LUMIBAND_EVIDENCE_DIR) {
    const out = path.join(process.env.LUMIBAND_EVIDENCE_DIR, 'accessibility');
    fs.mkdirSync(out, { recursive: true });
    await page.screenshot({ path: path.join(out, 'keyboard-writing-zoom-200.png') });
    fs.writeFileSync(path.join(out, 'keyboard-zoom-metrics.json'), JSON.stringify(zoom, null, 2));
  }
});

test('FE24F bounded browser stress releases audio tracks and object URLs during studio switching', async ({ page }, info) => {
  await page.addInitScript(() => {
    const trackers = {
      urls: new Set<string>(), tracks: new Set<MediaStreamTrack>(), intervals: new Set<number>(),
      requests: 0, mediaStarts: 0, createdUrls: 0,
    };
    const make = URL.createObjectURL.bind(URL);
    const revoke = URL.revokeObjectURL.bind(URL);
    URL.createObjectURL = (blob) => {
      const url = make(blob);
      trackers.createdUrls++;
      trackers.urls.add(url);
      return url;
    };
    URL.revokeObjectURL = (url) => { trackers.urls.delete(url); revoke(url); };
    const createInterval = window.setInterval.bind(window);
    const clearInterval = window.clearInterval.bind(window);
    Object.defineProperty(window, 'setInterval', {
      value: (handler: TimerHandler, ms?: number, ...rest: unknown[]) => {
        const id = createInterval(handler, ms, ...rest);
        trackers.intervals.add(id);
        return id;
      },
    });
    Object.defineProperty(window, 'clearInterval', {
      value: (id?: number) => {
        if (id !== undefined) trackers.intervals.delete(id);
        clearInterval(id);
      },
    });
    const getAudio = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = async (constraints) => {
      const stream = await getAudio(constraints);
      trackers.mediaStarts++;
      stream.getTracks().forEach((track) => trackers.tracks.add(track));
      return stream;
    };
    const doFetch = window.fetch.bind(window);
    window.fetch = async (...args) => {
      trackers.requests++;
      try { return await doFetch(...args); }
      finally { trackers.requests--; }
    };
    Object.defineProperty(window, '__fe24fMetrics', { value: () => ({
      liveTracks: [...trackers.tracks].filter((track) => track.readyState === 'live').length,
      activeObjectUrls: trackers.urls.size, intervals: trackers.intervals.size,
      outstandingFetch: trackers.requests, mediaStarts: trackers.mediaStarts, createdUrls: trackers.createdUrls,
      storageKeys: localStorage.length,
    }) });
  });
  await signIn(page);
  await page.goto('/speaking/practice');
  const read = () => page.evaluate(() => {
    const instrumented = window as unknown as { __fe24fMetrics(): { liveTracks: number; activeObjectUrls: number;
      intervals: number; outstandingFetch: number; mediaStarts: number; createdUrls: number; storageKeys: number } };
    return instrumented.__fe24fMetrics();
  });
  const mic = page.getByTestId('mic-record-toggle-button');
  await expect(mic).toBeVisible();
  const before = await read();
  const runs = [];
  for (let index = 0; index < 3; index++) {
    await mic.focus();
    await mic.press('Enter');
    await expect.poll(async () => (await read()).liveTracks).toBe(1);
    // MediaRecorder must capture real elapsed time from the synthetic Chromium mic.
    await page.waitForTimeout(900);
    await mic.press('Enter');
    await expect.poll(async () => (await read()).liveTracks).toBe(0);
    await expect.poll(async () => (await read()).activeObjectUrls).toBe(1);
    await page.getByRole('button', { name: 'Nghe lại', exact: true }).click();
    await page.getByRole('button', { name: 'Tạm dừng', exact: true }).click();
    await page.getByRole('button', { name: 'Xóa thu lại', exact: true }).click();
    await expect.poll(async () => (await read()).activeObjectUrls).toBe(0);
    await page.locator('.app-sidebar').getByRole('button', { name: 'Writing Studio' }).click();
    await expect(page).toHaveURL(/\/writing/);
    await page.locator('.app-sidebar').getByRole('button', { name: 'Speaking Studio' }).click();
    await expect(page).toHaveURL(/\/speaking/);
    await page.locator('.app-sidebar').getByRole('link', { name: 'Phòng thu luyện nói' }).click();
    await expect(mic).toBeVisible();
    runs.push(await read());
  }
  const after = await read();
  expect(after.mediaStarts).toBe(3);
  expect(after.liveTracks).toBe(0);
  expect(after.activeObjectUrls).toBe(0);
  expect(after.intervals).toBeLessThanOrEqual(before.intervals + 1);
  expect(after.outstandingFetch).toBe(0);
  expect(after.storageKeys).toBeLessThanOrEqual(before.storageKeys + 3);
  const evidence = JSON.stringify({ before, runs, after, mic: 'synthetic Chromium', iterations: 3 }, null, 2);
  await info.attach('resource-stress', { body: evidence, contentType: 'application/json' });
  if (process.env.LUMIBAND_EVIDENCE_DIR) {
    const out = path.join(process.env.LUMIBAND_EVIDENCE_DIR, 'performance');
    fs.mkdirSync(out, { recursive: true });
    fs.writeFileSync(path.join(out, 'bounded-media-stress.json'), evidence);
  }
});

test('FE24F handles a long typed draft and repeated mobile navigation dialogs', async ({ page }, info) => {
  await signIn(page);
  await page.goto('/writing/custom');
  await page.setViewportSize({ width: 360, height: 800 });
  const prompt = 'How do public libraries ensure access to learning resources for students working late? '.repeat(16);
  const draft = 'Sinh viên cần thêm không gian học tập yên tĩnh. '.repeat(100);
  await page.getByTestId('custom-writing-prompt-input').fill(prompt);
  const essay = page.getByTestId('custom-writing-essay-textarea');
  const started = Date.now();
  await essay.fill(draft);
  await essay.press('End');
  await essay.pressSequentially(' Local edit.', { delay: 5 });
  await expect(essay).toHaveValue(draft + ' Local edit.');
  const typingMs = Date.now() - started;
  const menu = page.getByTestId('workbench-mobile-menu-button');
  for (let index = 0; index < 4; index++) {
    await menu.press('Enter');
    await expect(page.getByRole('dialog')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toBeHidden();
    await expect(menu).toBeFocused();
  }
  const widths = await page.evaluate(() => ({ scroll: document.documentElement.scrollWidth, viewport: window.innerWidth }));
  expect(widths.scroll).toBeLessThanOrEqual(widths.viewport + 1);
  await info.attach('long-draft-metrics', { body: JSON.stringify({ typingMs, widths, characters: draft.length, dialogCycles: 4 }), contentType: 'application/json' });
});
