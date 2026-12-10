import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(__dirname, '..');
const candidateRoot = path.resolve(webRoot, '../..');
const v21ShotsRoot = path.resolve(
  candidateRoot,
  '../../references/v2.1/LUMIBAND-V2.1/screenshots',
);
const v2ShotsRoot = path.resolve(
  candidateRoot,
  '../../references/v2/LUMIBAND-V2/screenshots',
);

const evidenceRoot = process.env.LUMIBAND_EVIDENCE_DIR || path.join(candidateRoot, 'evidence');
const visualOutRoot = path.join(evidenceRoot, 'screenshots');
const v3OutDir = path.join(visualOutRoot, 'after');
const v21RefOutDir = path.join(visualOutRoot, 'v2.1-reference');
const v2SuppOutDir = path.join(visualOutRoot, 'v2-supplemental');
const browserEvidenceDir = path.join(evidenceRoot, 'browser');

for (const dir of [v3OutDir, v21RefOutDir, v2SuppOutDir, browserEvidenceDir]) {
  fs.mkdirSync(dir, { recursive: true });
}

// Copy V2.1 reference anchors and selected V2 supplemental anchors for side-by-side review
const v21ReferenceCopies = [
  ['desktop/01-landing-1440x900.png', '01-landing-1440x900.png'],
  ['desktop/02-login-c21-invitation-1440x900.png', '02-login-1440x900.png'],
  ['desktop/03-learning-home-1440x900.png', '03-learning-home-1440x900.png'],
  ['desktop/04-speaking-practice-focused-1440x900.png', '04-speaking-practice-focused-1440x900.png'],
  ['desktop/05-speaking-custom-c22-1440x900.png', '05-speaking-custom-1440x900.png'],
  ['desktop/06-writing-split-pane-1440x900.png', '06-writing-split-pane-1440x900.png'],
  ['desktop/07-writing-custom-1440x900.png', '07-writing-custom-1440x900.png'],
  ['desktop/08-providers-azure-f0-byok-1440x900.png', '08-providers-azure-f0-byok-1440x900.png'],
  ['desktop/09-question-bank-1440x900.png', '09-question-bank-1440x900.png'],
  ['error-states/01-writing-incomplete-ta-null-1440x900.png', '10-error-writing-incomplete-ta-null-1440x900.png'],
  ['error-states/02-empty-full-writing-rejected-1440x900.png', '11-error-empty-full-writing-rejected-1440x900.png'],
  ['mobile/01-landing-mobile-390x844.png', '12-mobile-landing-390x844.png'],
  ['mobile/02-speaking-practice-320x568.png', '13-mobile-speaking-practice-320x568.png'],
  ['tablet/01-writing-editor-tablet-768x1024.png', '14-tablet-writing-editor-768x1024.png'],
];

for (const [srcRel, destName] of v21ReferenceCopies) {
  const srcPath = path.join(v21ShotsRoot, srcRel);
  if (fs.existsSync(srcPath)) {
    fs.writeFileSync(path.join(v21RefOutDir, destName), fs.readFileSync(srcPath));
  }
}

const v2SupplementalCopies = [
  '06-onboarding-companion-1280x800.png',
  '08-notebooks-learning-loop-1440x900.png',
  '09-speaking-dashboard-1440x900.png',
  '11-speaking-result-1440x900.png',
  '14-writing-split-pane-laptop-1024x768.png',
  '15-writing-result-diff-1440x900.png',
];

for (const fileName of v2SupplementalCopies) {
  const srcPath = path.join(v2ShotsRoot, fileName);
  if (fs.existsSync(srcPath)) {
    fs.writeFileSync(path.join(v2SuppOutDir, fileName), fs.readFileSync(srcPath));
  }
}

const PORT = Number(process.env.VISUAL_CAPTURE_PORT || 3130);
const captureDist = process.env.VISUAL_FIXTURE_DIST;
const expectedBuildId = process.env.VISUAL_FIXTURE_BUILD_ID;
if (!captureDist || !/^\.next-[A-Za-z0-9-]+$/.test(captureDist) || !expectedBuildId
  || fs.readFileSync(path.join(webRoot, captureDist, 'BUILD_ID'), 'utf8').trim() !== expectedBuildId) {
  throw new Error('Set VISUAL_FIXTURE_DIST and VISUAL_FIXTURE_BUILD_ID to a verified fixture build.');
}
console.log('[visual fixture] BUILD_ID=' + expectedBuildId);
const BASE_URL = `http://127.0.0.1:${PORT}`;

async function waitForServerReady(url, timeoutMs = 45000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(url);
      if (res.ok) return;
    } catch {
      // retry
    }
    await new Promise((r) => setTimeout(r, 350));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

async function stabilizePage(page) {
  await page.locator('main#main-content h1').first().waitFor({ state: 'visible', timeout: 15000 });
  await page.evaluate(async () => {
    document.body.classList.add('reduce-motion');
    if (document.fonts && document.fonts.ready) {
      await document.fonts.ready;
    }
    const imgs = Array.from(document.querySelectorAll('img'));
    await Promise.all(
      imgs.map((img) => {
        if (img.complete) return Promise.resolve();
        return new Promise((resolve) => {
          img.addEventListener('load', () => resolve(), { once: true });
          img.addEventListener('error', () => resolve(), { once: true });
          setTimeout(() => resolve(), 2500);
        });
      }),
    );
  });
  await page.waitForTimeout(200);
}

async function auditZeroGreen(page, screenId) {
  return page.evaluate((id) => {
    function parseRgb(str) {
      if (!str) return null;
      const m = str.match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([\d.]+))?\s*\)/i);
      if (!m) return null;
      const r = Number(m[1]);
      const g = Number(m[2]);
      const b = Number(m[3]);
      const a = m[4] !== undefined ? Number(m[4]) : 1;
      if (a === 0) return null;
      return { r, g, b, raw: str };
    }
    function isPureUiGreen({ r, g, b }) {
      // Flag any green-dominant hue where green significantly exceeds both red and blue
      // (excludes warm cream/amber where R > G and cool cobalt/teal-free blue where B >= G)
      return g > 90 && g - r >= 28 && g - b >= 24;
    }
    const violations = [];
    const els = Array.from(document.querySelectorAll('*'));
    for (const el of els) {
      const cs = window.getComputedStyle(el);
      for (const prop of ['color', 'backgroundColor', 'borderTopColor', 'fill', 'stroke']) {
        const parsed = parseRgb(cs[prop]);
        if (parsed && isPureUiGreen(parsed)) {
          violations.push({
            screenId: id,
            tag: el.tagName.toLowerCase(),
            className: String(el.className || '').slice(0, 80),
            prop,
            value: parsed.raw,
          });
        }
      }
    }
    return violations;
  }, screenId);
}

async function measureUnclippedOverflow(page, label) {
  return page.evaluate((lbl) => {
    document.documentElement.classList.add('measure-unclipped');
    document.body.classList.add('measure-unclipped');
    const innerWidth = window.innerWidth;
    const innerHeight = window.innerHeight;
    const scrollWidth = document.documentElement.scrollWidth;
    const bodyScrollWidth = document.body.scrollWidth;
    const maxScrollWidth = Math.max(scrollWidth, bodyScrollWidth);
    const offenders = [];
    if (maxScrollWidth > innerWidth + 1) {
      for (const el of Array.from(document.querySelectorAll('*'))) {
        const rect = el.getBoundingClientRect();
        if (rect.right > innerWidth + 1.5 && window.getComputedStyle(el).position !== 'fixed') {
          offenders.push({
            tag: el.tagName.toLowerCase(),
            className: String(el.className || '').slice(0, 80),
            right: Math.round(rect.right),
            width: Math.round(rect.width),
          });
          if (offenders.length >= 8) break;
        }
      }
    }
    document.documentElement.classList.remove('measure-unclipped');
    document.body.classList.remove('measure-unclipped');
    return {
      label: lbl,
      viewport: `${innerWidth}x${innerHeight}`,
      innerWidth,
      scrollWidth: maxScrollWidth,
      overflowPx: Math.max(0, maxScrollWidth - innerWidth),
      pass: maxScrollWidth <= innerWidth + 1,
      offenders,
    };
  }, label);
}

async function main() {
  const existing = await fetch(BASE_URL).catch(() => null);
  if (existing) throw new Error('The visual capture port is already in use.');
  const server = spawn(
    process.execPath,
    ['./node_modules/next/dist/bin/next', 'start', '-H', '127.0.0.1', '-p', String(PORT)],
    {
      cwd: webRoot,
      env: {
        ...process.env,
        NODE_ENV: 'production',
        NEXT_DIST_DIR: captureDist,
        NEXT_PUBLIC_API_MODE: 'fixture',
        NEXT_PUBLIC_API_VERSION: 'v2',
        NEXT_PUBLIC_API_PROFILE: 'custom-practice-v1',
        NEXT_PUBLIC_ENABLE_FIXTURE_E2E: '1',
      },
      stdio: 'pipe',
    },
  );

  let serverLogs = '';
  server.stdout.on('data', (d) => {
    serverLogs += d.toString();
  });
  server.stderr.on('data', (d) => {
    serverLogs += d.toString();
  });

  const executablePath = fs.existsSync('/tmp/pw_browsers/chromium-1255/chrome-linux64/chrome')
    ? '/tmp/pw_browsers/chromium-1255/chrome-linux64/chrome'
    : undefined;

  let browser;
  try {
    await waitForServerReady(`${BASE_URL}/landing`);
    browser = await chromium.launch({
      ...(executablePath ? { executablePath } : {}),
      args: [
        '--no-sandbox',
        '--disable-setuid-sandbox',
        '--disable-dev-shm-usage',
        '--use-fake-ui-for-media-stream',
        '--use-fake-device-for-media-stream',
      ],
    });

    const zeroGreenViolations = [];
    const overflowChecks = [];
    const capturedManifest = [];

    const capture = async (page, fileName, opts = { fullPage: false }) => {
      await stabilizePage(page);
      const outPath = path.join(v3OutDir, fileName);
      await page.screenshot({ path: outPath, fullPage: Boolean(opts.fullPage) });
      const greenIssues = await auditZeroGreen(page, fileName);
      zeroGreenViolations.push(...greenIssues);
      const overflow = await measureUnclippedOverflow(page, fileName);
      overflowChecks.push(overflow);
      const brokenImages = await page.evaluate(() =>
        Array.from(document.querySelectorAll('img'))
          .filter((img) => !img.complete || img.naturalWidth === 0)
          .map((img) => img.getAttribute('src')),
      );
      capturedManifest.push({
        fileName,
        url: page.url(),
        viewport: overflow.viewport,
        fullPage: Boolean(opts.fullPage),
        overflowPass: overflow.pass,
        overflowPx: overflow.overflowPx,
        zeroGreenViolations: greenIssues.length,
        brokenImages,
      });
    };

    // 1. Desktop 1440x900 public & auth screens
    const ctxDesktop = await browser.newContext({
      viewport: { width: 1440, height: 900 },
      deviceScaleFactor: 1,
    });
    const page = await ctxDesktop.newPage();

    await page.goto(`${BASE_URL}/landing`, { waitUntil: 'networkidle' });
    await capture(page, '01-landing-viewport-1440x900.png', { fullPage: false });
    await capture(page, '01b-landing-fullpage-1440x900.png', { fullPage: true });

    await page.goto(`${BASE_URL}/login`, { waitUntil: 'networkidle' });
    await capture(page, '02-login-1440x900.png', { fullPage: false });

    // Sign in as Minh Anh (provisioned fixture learner)
    await page.getByTestId('login-submit-button').click();
    await page.waitForURL('**/home');
    await page.locator('main#main-content h1').first().waitFor({ state: 'visible' });
    const toastClose = page.locator('.toast button');
    if (await toastClose.count() > 0) await toastClose.first().click();
    await capture(page, '03-learning-home-1440x900.png', { fullPage: false });

    // Onboarding screen
    await page.goto(`${BASE_URL}/onboarding`, { waitUntil: 'networkidle' });
    await capture(page, '03b-onboarding-1440x900.png', { fullPage: false });

    // Speaking Dashboard + Focused Practice + Custom Speaking
    await page.goto(`${BASE_URL}/speaking`, { waitUntil: 'networkidle' });
    await capture(page, '04a-speaking-dashboard-1440x900.png', { fullPage: false });

    await page.goto(`${BASE_URL}/speaking/practice`, { waitUntil: 'networkidle' });
    await capture(page, '04-speaking-practice-focused-1440x900.png', { fullPage: false });

    // Attach synthetic WAV and submit to capture real Speaking Result screen!
    await page.getByTestId('generate-demo-wav-button').click();
    await page.waitForTimeout(350);
    const spkAudioC = page.getByTestId('speaking-consent-audio');
    if (!(await spkAudioC.isChecked())) await spkAudioC.check();
    const spkTextC = page.getByTestId('speaking-consent-text');
    if (!(await spkTextC.isChecked())) await spkTextC.check();
    await page.getByTestId('submit-speaking-button').click();
    await page.waitForURL('**/speaking/result**', { timeout: 15000 });
    await capture(page, '04b-speaking-result-1440x900.png', { fullPage: false });

    await page.goto(`${BASE_URL}/speaking/custom`, { waitUntil: 'networkidle' });
    await capture(page, '05-speaking-custom-1440x900.png', { fullPage: false });

    // Writing Dashboard + Split-Pane Editor + Custom Writing
    await page.goto(`${BASE_URL}/writing`, { waitUntil: 'networkidle' });
    await capture(page, '06a-writing-dashboard-1440x900.png', { fullPage: false });

    await page.goto(`${BASE_URL}/writing/editor?task=task1&module=academic&prompt=wrt-t1-acad-bar`, {
      waitUntil: 'networkidle',
    });
    await capture(page, '06-writing-split-pane-1440x900.png', { fullPage: false });

    // Submit a real Writing Task 2 essay to capture Writing Result + v2 Revision!
    await page.goto(`${BASE_URL}/writing/editor?task=task2&module=academic&prompt=wt2-urban-transit-01`, {
      waitUntil: 'networkidle',
    });
    await page.getByTestId('essay-editor-textarea').fill(
      'In rapidly expanding metropolitan areas, municipal governments face competing priorities between widening urban highways and funding electrified rail and bus rapid transit. While road widening can ease short-term bottlenecks on outer ring roads, I strongly believe that mass public transit deserves primary investment because induced traffic demand quickly refills extra highway lanes whereas rail corridors move thousands of commuters cleanly every hour.',
    );
    await page.waitForTimeout(750);
    const wrtC = page.getByTestId('writing-consent-text-checkbox');
    if (!(await wrtC.isChecked())) await wrtC.check();
    await page.getByTestId('submit-essay-button').click();
    await page.waitForURL('**/writing/result**', { timeout: 15000 });
    await capture(page, '06b-writing-result-1440x900.png', { fullPage: false });

    await page.goto(`${BASE_URL}/writing/custom`, { waitUntil: 'networkidle' });
    await capture(page, '07-writing-custom-1440x900.png', { fullPage: false });

    // Providers / Azure Speech F0 BYOK + Question Bank + Notebooks
    await page.goto(`${BASE_URL}/providers`, { waitUntil: 'networkidle' });
    await capture(page, '08-providers-azure-f0-byok-1440x900.png', { fullPage: false });

    await page.goto(`${BASE_URL}/question-bank`, { waitUntil: 'networkidle' });
    await capture(page, '09-question-bank-1440x900.png', { fullPage: false });

    await page.goto(`${BASE_URL}/notebooks`, { waitUntil: 'networkidle' });
    await capture(page, '09b-notebooks-1440x900.png', { fullPage: false });

    // Error / Honest Incomplete State 1: Academic Task 1 without visual -> TA=null & overall=null
    await page.goto(`${BASE_URL}/writing/editor?task=task1&module=academic&prompt=wrt-t1-acad-bar`, {
      waitUntil: 'networkidle',
    });
    await page.getByTestId('toggle-no-visual-button').click();
    await page.getByTestId('essay-editor-textarea').fill(
      'Overall, weekly independent study hours increased across all four university faculties between 2015 and 2025, with Medicine remaining the highest throughout the decade while Engineering recorded the steepest growth.',
    );
    await page.waitForTimeout(750);
    const t1NoVisConsent = page.getByTestId('writing-consent-text-checkbox');
    if (!(await t1NoVisConsent.isChecked())) await t1NoVisConsent.check();
    await page.getByTestId('submit-essay-button').click();
    await page.waitForURL('**/writing/result**', { timeout: 15000 });
    await page.locator('main#main-content h1').first().waitFor({ state: 'visible' });
    const t1Toast = page.locator('.toast button');
    if (await t1Toast.count() > 0) await t1Toast.first().click();
    await capture(page, '10-error-writing-incomplete-ta-null-1440x900.png', {
      fullPage: false,
    });

    // Error State 2: Empty Full Writing submission rejected with zero fake Band 7
    await page.goto(`${BASE_URL}/writing/mock`, { waitUntil: 'networkidle' });
    await page.getByTestId('full-writing-submit-button').click();
    await page.waitForTimeout(250);
    await capture(page, '11-error-empty-full-writing-rejected-1440x900.png', {
      fullPage: false,
    });
    await page.goto(`${BASE_URL}/writing/mock`, { waitUntil: 'networkidle' });
    await capture(page, '18-full-writing-approved-stimulus-1440x900.png', { fullPage: false });


    // Dark theme visual check on Learning Home
    await page.goto(`${BASE_URL}/home`, { waitUntil: 'networkidle' });
    await page.evaluate(() => {
      document.documentElement.setAttribute('data-theme', 'dark');
    });
    await capture(page, '15-dark-theme-home-1440x900.png', { fullPage: false });
    await page.goto(`${BASE_URL}/speaking/practice`, { waitUntil: 'networkidle' });
    await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'dark'));
    await capture(page, '15b-dark-theme-speaking-practice-1440x900.png', { fullPage: false });
    const activeSpeakingContrast = await page.locator('.app-sidebar [aria-current="page"]').evaluate((node) => {
      const computed = getComputedStyle(node);
      const linear = (value) => {
        const s = value / 255;
        return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
      };
      const luminance = (rgb) => {
        const [r, g, b] = rgb.match(/\d+/g).map(Number);
        return 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b);
      };
      const values = [luminance(computed.color), luminance(computed.backgroundColor)].sort((a, b) => b - a);
      return { foreground: computed.color, background: computed.backgroundColor,
        ratio: Number(((values[0] + 0.05) / (values[1] + 0.05)).toFixed(3)) };
    });
    fs.writeFileSync(path.join(browserEvidenceDir, 'dark-speaking-contrast.json'),
      JSON.stringify(activeSpeakingContrast, null, 2));

    await page.evaluate(() => {
      document.documentElement.setAttribute('data-theme', 'light');
    });

    // Responsive 10-viewport sweep across critical routes + specific V2.1 mobile/tablet anchors
    const ctxMobileAnon = await browser.newContext({
      viewport: { width: 390, height: 844 },
      deviceScaleFactor: 1,
    });
    const mobLandingPage = await ctxMobileAnon.newPage();
    await mobLandingPage.goto(`${BASE_URL}/landing`, { waitUntil: 'networkidle' });
    await capture(mobLandingPage, '12-mobile-landing-viewport-390x844.png', { fullPage: false });
    await capture(mobLandingPage, '12b-mobile-landing-fullpage-390x844.png', { fullPage: true });
    await ctxMobileAnon.close();

    await page.setViewportSize({ width: 320, height: 568 });
    await page.goto(`${BASE_URL}/speaking/practice`, { waitUntil: 'networkidle' });
    await capture(page, '13-mobile-speaking-practice-320x568.png', { fullPage: false });

    await page.setViewportSize({ width: 768, height: 1024 });
    await page.goto(`${BASE_URL}/writing/editor?task=task1&module=academic&prompt=wrt-t1-acad-bar`, {
      waitUntil: 'networkidle',
    });
    await capture(page, '14-tablet-writing-editor-768x1024.png', { fullPage: false });

    await page.setViewportSize({ width: 1024, height: 768 });
    await capture(page, '16-laptop-compact-rail-writing-1024x768.png', { fullPage: false });

    await page.setViewportSize({ width: 1920, height: 1080 });
    await page.goto(`${BASE_URL}/landing`, { waitUntil: 'networkidle' });
    await capture(page, '17-widescreen-landing-1920x1080.png', { fullPage: false });

    // Full 10-viewport overflow matrix across canonical workspaces
    const tenViewports = [
      [320, 568],
      [360, 800],
      [390, 844],
      [430, 932],
      [844, 390], // landscape mobile
      [768, 1024],
      [1024, 768],
      [1280, 800],
      [1440, 900],
      [1920, 1080],
    ];
    const sweepRoutes = [
      '/landing',
      '/login',
      '/home',
      '/speaking/practice',
      '/writing/editor',
      '/question-bank',
      '/providers',
    ];
    for (const [w, h] of tenViewports) {
      await page.setViewportSize({ width: w, height: h });
      for (const route of sweepRoutes) {
        await page.goto(`${BASE_URL}${route}`, { waitUntil: 'networkidle' });
        await stabilizePage(page);
        const res = await measureUnclippedOverflow(page, `${route}@${w}x${h}`);
        overflowChecks.push(res);
      }
    }

    await ctxDesktop.close();

    fs.writeFileSync(
      path.join(browserEvidenceDir, 'zero-green-computed-audit.json'),
      JSON.stringify(
        {
          checkedAtIso: new Date().toISOString(),
          screensAudited: capturedManifest.length,
          totalViolations: zeroGreenViolations.length,
          violations: zeroGreenViolations,
        },
        null,
        2,
      ),
    );

    const failedOverflow = overflowChecks.filter((c) => !c.pass);
    fs.writeFileSync(
      path.join(browserEvidenceDir, 'responsive-10-viewport-overflow.json'),
      JSON.stringify(
        {
          checkedAtIso: new Date().toISOString(),
          totalMeasurements: overflowChecks.length,
          failedCount: failedOverflow.length,
          failedOverflow,
          measurements: overflowChecks,
        },
        null,
        2,
      ),
    );

    fs.writeFileSync(
      path.join(visualOutRoot, 'CAPTURE-MANIFEST.json'),
      JSON.stringify(
        {
          capturedAtIso: new Date().toISOString(),
          totalScreenshots: capturedManifest.length,
          zeroGreenViolations: zeroGreenViolations.length,
          overflowFailures: failedOverflow.length,
          screenshots: capturedManifest,
        },
        null,
        2,
      ),
    );

    console.log(
      `Captured ${capturedManifest.length} screenshots. Zero-green violations: ${zeroGreenViolations.length}. Overflow failures: ${failedOverflow.length}/${overflowChecks.length}.`,
    );
    if (failedOverflow.length > 0) {
      console.log('Overflow offenders:', JSON.stringify(failedOverflow, null, 2));
    }
    if (zeroGreenViolations.length > 0) {
      console.log('Green offenders:', JSON.stringify(zeroGreenViolations.slice(0, 10), null, 2));
    }
  } finally {
    if (browser) await browser.close();
    server.kill('SIGTERM');
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
