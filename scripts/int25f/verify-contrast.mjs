import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(path.join(process.env.FE24_WEB_DIR, 'package.json'));
const { chromium, expect } = require('@playwright/test');
const { AxeBuilder } = require('@axe-core/playwright');
const browser = await chromium.launch({ headless: true });
const baseline = process.argv.includes('--css-only');
const output = process.env.FE24_BROWSER_EVIDENCE;
const results = [];
const studios = [['home', ''], ['speaking', 'speaking'], ['writing', 'writing']];
await fs.mkdir(output, { recursive: true });

async function measure(link) {
  return link.evaluate(node => {
    const color = (value) => value.match(/[\d.]+/g).map(Number);
    const composite = (a, b) => a.slice(0, 3).map((v, i) => v * (a[3] ?? 1) + b[i] * (1 - (a[3] ?? 1)));
    const bg = (node, base) => node ? composite(color(getComputedStyle(node).backgroundColor), bg(node.parentElement, base)) : base;
    const luminance = (rgb) => rgb.slice(0, 3).map(n => n / 255)
      .map(n => n <= 0.04045 ? n / 12.92 : ((n + 0.055) / 1.055) ** 2.4)
      .reduce((sum, n, i) => sum + n * [0.2126, 0.7152, 0.0722][i], 0);
    const ratio = (a, b) => {
      const values = [luminance(a), luminance(b)].sort((x, y) => x - y);
      return (values[1] + 0.05) / (values[0] + 0.05);
    };
    const label = node.querySelector('span:last-child') ?? node;
    const fg = color(getComputedStyle(label).color);
    const styles = getComputedStyle(node);
    // Test both extremes for the page behind the translucent fixed nav.
    const nav = node.closest('.mobile-bottom-nav');
    const bgs = [[0, 0, 0], [255, 255, 255]].map(base => composite(color(getComputedStyle(nav).backgroundColor), base));
    const textBgs = bgs.map(base => composite(color(styles.backgroundColor), base));
    const outline = color(styles.outlineColor);
    return {
      selector: '.mobile-bottom-nav > .mob-nav-item' + (node.classList.contains('is-active') ? '.is-active' : ':not(.is-active)'),
      text: label.textContent.trim(), foreground: getComputedStyle(label).color,
      linkBackground: styles.backgroundColor, navBackground: getComputedStyle(nav).backgroundColor,
      actualCompositedBackground: bg(node, [255, 255, 255]),
      textContrast: Math.min(...textBgs.map(back => ratio(composite(fg, back), back))),
      focusVisible: node.matches(':focus-visible'),
      outlineStyle: styles.outlineStyle,
      outlineContrast: Math.min(...bgs.map(back => ratio(composite(outline, back), back))),
    };
  });
}

try {
  const origin = baseline ? undefined : new URL(process.env.FE24_ORIGIN);
  if (origin) assert.equal(origin.hostname, '127.0.0.1');
  const context = await browser.newContext({ baseURL: origin?.href, reducedMotion: 'reduce' });
  const page = await context.newPage();
  if (!baseline) {
    const [account] = JSON.parse((await fs.readFile(process.env.FE24_ACCOUNTS_FILE, 'utf8')).replace(/^\uFEFF/, '')).ephemeral_dev_accounts;
    await page.goto('/login');
    await page.getByTestId('login-email-input').fill(account.email);
    await page.getByTestId('login-password-input').fill(account.password);
    await page.locator('#auth-invite').fill(account.invitation_code);
    await page.getByTestId('login-submit-button').click();
    await page.waitForURL('**/home');
  }
  for (const width of [320, 390, 430, 1440]) {
    for (const theme of ['light', 'dark']) {
      for (const [route, studio] of studios) {
        await page.setViewportSize({ width, height: 900 });
        if (baseline) {
          await page.setContent('<html data-theme="' + theme + '"><body><main data-studio="' + studio +
            '"><nav class="mobile-bottom-nav"><a class="mob-nav-item is-active" href="#a"><span>' + route +
            '</span></a><a class="mob-nav-item" href="#b"><span>Khác</span></a></nav></main></body></html>');
          await page.addStyleTag({ path: path.join(process.env.FE24_WEB_DIR, 'src/styles/lumiband.css') });
        } else {
          await page.goto('/' + route);
          await expect(page.locator('.workbench-shell')).toBeVisible();
          if (await page.locator('html').getAttribute('data-theme') !== theme) {
            await page.getByRole('button', { name: /Chuyển sang giao diện (sáng|tối)/ }).click();
          }
          await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
        }
        const nav = page.locator('.mobile-bottom-nav');
        if (width === 1440) {
          await expect(nav).toBeHidden();
          if (!baseline) await expect(page.locator('.app-sidebar')).toBeVisible();
          results.push({ route, width, theme, desktop: 'PASS' });
          continue;
        }
        const active = nav.locator('.mob-nav-item.is-active').first();
        const inactive = nav.locator('.mob-nav-item:not(.is-active)').first();
        await expect(active).toBeVisible();
        await expect(inactive).toBeVisible();
        const normal = [await measure(active), await measure(inactive)];
        await page.keyboard.press('Tab');
        await active.focus();
        const focusActive = await measure(active);
        await inactive.focus();
        const focusInactive = await measure(inactive);
        const passText = normal.every(row => row.textContrast >= 4.5);
        const passFocus = [focusActive, focusInactive].every(row =>
          row.focusVisible && row.outlineStyle !== 'none' && row.outlineContrast >= 3 && row.textContrast >= 4.5);
        const axe = !baseline && await new AxeBuilder({ page }).include('.mobile-bottom-nav')
          .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']).analyze();
        const violations = axe ? axe.violations.map(({ id, nodes }) => ({ id, nodes: nodes.map(node => node.target) })) : [];
        results.push({ route, width, theme, passText, passFocus, normal, focusActive, focusInactive, violations });
        if (!baseline) await page.screenshot({ path: path.join(output, route + '-' + theme + '-' + width + '.png') });
      }
    }
  }
} finally {
  await browser.close();
  await fs.writeFile(path.join(output, 'contrast.json'), JSON.stringify(results, null, 2));
}
const failed = results.filter(row => row.passText === false || row.passFocus === false || row.violations?.length);
console.log('Contrast rows', results.length, 'failed', failed.length);
assert.equal(failed.length, 0);
