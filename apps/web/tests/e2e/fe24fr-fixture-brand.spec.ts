import { expect, test, type Page } from '@playwright/test';

const iconDir = '/lumiband/assets/icons';

async function verifyBrandMark(page: Page) {
  const mark = page.locator('.brand-mark:visible');
  await expect(mark).toHaveCount(1);
  await expect(mark).toHaveAttribute('src', iconDir + '/mimi-brand.webp');
  await expect(mark).toHaveAttribute('alt', '');
  await expect.poll(() => mark.evaluate(async (image: HTMLImageElement) => {
    await image.decode();
    const box = image.getBoundingClientRect();
    return [image.naturalWidth, image.naturalHeight, box.width, box.height];
  })).toEqual([96, 96, 38, 38]);
}

test('FE24FR serves the Mimi mark in public and studio navigation and the current tab icons', async ({ page, request }) => {
  await page.goto('/landing');
  await verifyBrandMark(page);
  const tabIcons = page.locator('link[rel="icon"]');
  await expect(tabIcons).toHaveCount(5);
  for (const size of [16, 32, 48, 192, 512]) {
    const href = iconDir + '/mimi-icon-' + size + '.png';
    await expect(tabIcons.and(page.locator('link[href="' + href + '"]')))
      .toHaveAttribute('sizes', size + 'x' + size);
    const response = await request.get(href);
    expect(response.ok()).toBe(true);
    expect(response.headers()['content-type']).toContain('image/png');
    const bytes = await response.body();
    expect([bytes.readUInt32BE(16), bytes.readUInt32BE(20)]).toEqual([size, size]);
  }
  await expect(page.locator('link[rel="apple-touch-icon"]')).toHaveAttribute('href', iconDir + '/mimi-apple-touch.png');
  const fallback = await request.get('/favicon.ico');
  expect(fallback.ok()).toBe(true);
  const ico = await fallback.body();
  expect([ico.readUInt16LE(2), ico.readUInt16LE(4), ico[6], ico[22], ico[38]]).toEqual([1, 3, 16, 32, 48]);

  await page.setViewportSize({ width: 390, height: 844 });
  await verifyBrandMark(page);
  await page.getByTestId('public-mobile-menu-button').click();
  await expect(page.getByTestId('public-mobile-drawer')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByTestId('public-mobile-drawer')).toBeHidden();
  await page.setViewportSize({ width: 1440, height: 900 });

  await page.goto('/login');
  await verifyBrandMark(page);
  await page.getByTestId('login-email-input').fill('minh.anh@lumiband.local');
  await page.getByTestId('login-password-input').fill('LumiBand-Demo-2026!');
  await page.getByTestId('login-submit-button').click();
  await expect(page.getByTestId('overview-signed-in-panel')).toBeVisible();
  await verifyBrandMark(page);
  for (const route of ['/speaking', '/writing']) {
    await page.goto(route);
    await verifyBrandMark(page);
  }
  await page.getByRole('button', { name: 'Chuyển sang giao diện tối', exact: true }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await verifyBrandMark(page);
});
