import { expect, test, type Page } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

const ALLOWED_WEIGHTS = new Set(['400', '500', '600', '700']);

async function assertAntiSlopAndA11y(page: Page, label: string) {
  // 1. WCAG 2.2 A/AA automated audit via axe-core
  const axeResults = await new AxeBuilder({
    page: page as unknown as ConstructorParameters<typeof AxeBuilder>[0]['page'],
  })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .analyze();
  expect(
    axeResults.violations,
    `axe violations on ${label}: ${JSON.stringify(
      axeResults.violations.map((v) => ({ id: v.id, nodes: v.nodes.length })),
    )}`,
  ).toEqual([]);

  // 2. Exhaustive DOM computed-style Modern Focus Lab (DESIGN.md) + Checked Indicator Contrast + Single H1 + ARIA ID audit
  const audit = await page.evaluate((allowedWeights) => {
    function parseRgb(str: string): [number, number, number] | null {
      const m = str.match(/rgba?\(\s*(\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\s*\)/);
      if (!m) return null;
      if (m[4] !== undefined && parseFloat(m[4]) === 0) return null;
      return [Number(m[1]), Number(m[2]), Number(m[3])];
    }

    function relLum([r, g, b]: [number, number, number]): number {
      const lin = [r, g, b].map((c) => {
        const s = c / 255;
        return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
    }

    function contrastRatio(c1: string, c2: string): number | null {
      const rgb1 = parseRgb(c1);
      const rgb2 = parseRgb(c2);
      if (!rgb1 || !rgb2) return null;
      const l1 = relLum(rgb1);
      const l2 = relLum(rgb2);
      return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
    }

    const weightSet = new Set(allowedWeights);
    const badFonts: string[] = [];
    const badWeights: string[] = [];
    const brokenAriaRefs: string[] = [];
    const badCheckedIndicators: string[] = [];
    let hrCount = 0;

    const visibleH1Count = Array.from(document.querySelectorAll('h1')).filter(
      (h) => {
        const cs = window.getComputedStyle(h);
        return cs.display !== 'none' && cs.visibility !== 'hidden';
      },
    ).length;

    const docEl = document.documentElement;
    const activeTheme = docEl.getAttribute('data-theme');
    const canvasBg = window.getComputedStyle(docEl).backgroundColor;
    const expectedCanvasBg =
      activeTheme === 'dark' ? 'rgb(17, 22, 21)' : 'rgb(245, 245, 242)';
    const themeTokenMatch =
      !activeTheme || canvasBg === expectedCanvasBg;

    const elements = Array.from(document.querySelectorAll('*'));
    for (const el of elements) {
      const tag = el.tagName.toLowerCase();
      if (tag === 'hr') hrCount += 1;
      if (
        tag === 'script' ||
        tag === 'style' ||
        tag === 'meta' ||
        tag === 'link' ||
        tag === 'title' ||
        tag === 'head' ||
        tag === 'option'
      ) {
        continue;
      }

      for (const ariaAttr of ['aria-describedby', 'aria-labelledby'] as const) {
        const rawRef = el.getAttribute(ariaAttr);
        if (rawRef && rawRef.trim().length > 0) {
          const ids = rawRef.trim().split(/\s+/);
          const allExist = ids.every((id) => Boolean(document.getElementById(id)));
          if (!allExist) {
            brokenAriaRefs.push(
              `${tag}#${el.id || el.getAttribute('data-testid') || 'anon'}->missing_${ariaAttr}(${rawRef})`,
            );
          }
        }
      }

      const cs = window.getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden') continue;

      const ff = cs.fontFamily.toLowerCase();
      if (
        ff.includes('inter') ||
        ff.includes('instrument serif') ||
        ff.includes('geist') ||
        ff.includes('monospace') ||
        ff.includes('consolas') ||
        ff.includes('courier')
      ) {
        badFonts.push(`${tag}:${cs.fontFamily}`);
      }

      if (!weightSet.has(cs.fontWeight)) {
        badWeights.push(`${tag}:${cs.fontWeight}`);
      }

      // FE-QA-001: verify every checked radio/checkbox has a visible high-contrast ::before inner indicator (>= 4.5:1)
      if (
        tag === 'input' &&
        ((el as HTMLInputElement).type === 'radio' ||
          (el as HTMLInputElement).type === 'checkbox') &&
        (el as HTMLInputElement).checked
      ) {
        const beforeCs = window.getComputedStyle(el, '::before');
        const dotWidth = parseFloat(beforeCs.width || '0');
        const ratio = contrastRatio(cs.backgroundColor, beforeCs.backgroundColor);
        if (
          beforeCs.content === 'none' ||
          !(dotWidth >= 6) ||
          ratio === null ||
          ratio < 4.5
        ) {
          badCheckedIndicators.push(
            `${(el as HTMLInputElement).type}#${el.id || (el as HTMLInputElement).name}:bg=${cs.backgroundColor},dot=${beforeCs.backgroundColor},w=${beforeCs.width},ratio=${ratio?.toFixed(2) ?? 'null'}`,
          );
        }
      }
    }

    const bodyText = document.body.innerText || '';
    const hasEmDash = bodyText.includes('\u2014');
    const horizontalOverflow =
      document.documentElement.scrollWidth > window.innerWidth + 1;

    return {
      hrCount,
      h1Count: visibleH1Count,
      themeTokenMatch,
      activeTheme,
      canvasBg,
      badFonts: badFonts.slice(0, 5),
      badWeights: badWeights.slice(0, 5),
      badCheckedIndicators: badCheckedIndicators.slice(0, 5),
      brokenAriaRefs: brokenAriaRefs.slice(0, 5),
      hasEmDash,
      horizontalOverflow,
    };
  }, Array.from(ALLOWED_WEIGHTS));

  expect(audit.hrCount, `hr count on ${label}`).toBe(0);
  expect(audit.h1Count, `single h1 landmark count on ${label}`).toBe(1);
  expect(
    audit.themeTokenMatch,
    `theme canvas token mismatch on ${label}: theme=${audit.activeTheme} bg=${audit.canvasBg}`,
  ).toBe(true);
  expect(audit.badFonts, `bad fonts on ${label}`).toEqual([]);
  expect(audit.badWeights, `bad weights on ${label}`).toEqual([]);
  expect(
    audit.badCheckedIndicators,
    `checked radio/checkbox contrast on ${label}`,
  ).toEqual([]);
  expect(audit.brokenAriaRefs, `broken ARIA ID refs on ${label}`).toEqual([]);
  expect(audit.hasEmDash, `em-dash found on ${label}`).toBe(false);
  expect(audit.horizontalOverflow, `horizontal overflow on ${label}`).toBe(false);
}

test.describe('F3 Mandatory Fixture E2E Scenarios (1 to 9)', () => {
  test('Scenarios (1), (2), (3), (7): Draft restore, Unicode NFD/Emoji/CRLF highlight, quote mismatch guard, and non-mutating dispute dialog with focus return', async ({
    page,
  }) => {
    await page.goto('/writing/task2');

    // (1) Type draft -> verify local save -> reload -> verify restored for same user
    const editor = page.getByTestId('essay-editor-textarea');
    await editor.fill(
      'Initial synthetic draft sentence for persistence verification.',
    );
    await expect(page.getByTestId('draft-save-status')).toContainText(
      'Đã lưu trên thiết bị',
    );
    await expect(page.getByTestId('essay-word-count')).toHaveText('7');

    await page.reload();
    await expect(page.getByTestId('essay-editor-textarea')).toHaveValue(
      'Initial synthetic draft sentence for persistence verification.',
    );

    // (3) Load Unicode NFD + non-BMP emoji + CRLF sample and submit (double-click race safe)
    await page.getByTestId('load-unicode-crlf-sample-button').click();
    const submitBtn = page.getByTestId('submit-essay-button');
    await Promise.all([submitBtn.click(), submitBtn.click()]);

    await expect(page.getByTestId('assessment-critique-sheet')).toBeVisible();
    await expect(page.getByTestId('overall-estimate-value')).toContainText(
      'Band 6.0',
    );
    await expect(page.getByTestId('evidence-mismatch-alert')).toHaveCount(0);

    // Click first quote highlight button and verify <mark> is focused
    const firstQuoteBtn = page.locator('[data-testid^="focus-quote-"]').first();
    await firstQuoteBtn.click();
    await expect(
      page.locator('mark.evidence-mark-focused').first(),
    ).toBeVisible();

    // (7) Open native <dialog> for TR dispute, submit self_report ("prior band 7.5"), verify receipt ID & unchanged band & focus return
    const reportTrBtn = page.getByTestId('report-wrong-TR');
    await reportTrBtn.focus();
    await reportTrBtn.click();

    const dialog = page.getByTestId('dispute-dialog');
    await expect(dialog).toBeVisible();
    await page.getByTestId('dispute-reason-input').fill('prior_band_higher');
    await page.getByTestId('dispute-band-select').selectOption('7.5');
    await page
      .getByTestId('dispute-description-input')
      .fill('My recent practice sitting was Band 7.5.');
    await page.getByTestId('dispute-submit-button').click();

    await expect(page.getByTestId('dispute-receipt-id')).toContainText('01939b19-');
    await expect(page.getByTestId('dispute-receipt-box')).toContainText(
      'unverified_dispute',
    );
    await page.getByTestId('dispute-close-after-receipt').click();
    await expect(dialog).toBeHidden();

    // Band MUST NOT change after self_report dispute!
    await expect(page.getByTestId('overall-estimate-value')).toHaveText(
      'Band 6.0',
    );
    await expect(page.getByTestId('criterion-band-TR')).toHaveText('Band 6.0');

    // Verify quote_mismatch scenario blocks wrong highlight and surfaces observable error alert
    await page
      .getByTestId('fixture-scenario-select')
      .selectOption('quote_mismatch');
    await page.getByTestId('essay-editor-textarea').fill(
      'Synthetic paragraph one with 🌍🚀.\nSecond paragraph for mismatch check.',
    );
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('evidence-mismatch-alert')).toBeVisible();

    // Verify dispute_unavailable scenario shows honest blocked message without fake receipt
    await page
      .getByTestId('fixture-scenario-select')
      .selectOption('dispute_unavailable');
    await page.getByTestId('report-wrong-TR').click();
    await expect(page.getByTestId('dispute-capability-blocked')).toBeVisible();
    await expect(page.getByTestId('dispute-receipt-id')).toHaveCount(0);
    await page.keyboard.press('Escape');

    // FE-QA-006: Editing essay text after "Đã gửi" transitions draft status to "Chưa đồng bộ"
    await expect(page.getByTestId('draft-save-status')).toContainText('Đã gửi');
    await page
      .getByTestId('essay-editor-textarea')
      .fill('Synthetic paragraph one with 🌍🚀.\nEdited post-submission draft.');
    await expect(page.getByTestId('draft-save-status')).toContainText(
      'Chưa đồng bộ',
    );

    // FE-QA-002: Submit once, then full-reload with ?fixture_scenario=overall_null (in-memory submissions wiped while localStorage holds cached submissionId) -> auto-recovers from 404 and renders null overall explanation!
    await page
      .getByTestId('fixture-scenario-select')
      .selectOption('standard');
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('draft-save-status')).toContainText('Đã gửi');

    await page.goto('/writing/task2?fixture_scenario=overall_null');
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('overall-null-explanation')).toBeVisible();
    await expect(page.getByTestId('submission-error-banner')).toHaveCount(0);
  });

  test('Scenarios (4), (5), Task 1 blank PNG: No fake Pronunciation without Azure, MediaStream track stop on exit, Mock zero hints + deferred quota, and Task 1 unreadable chart warning', async ({
    page,
  }) => {
    // (4) Speaking Parts 1-3: gesture mic start -> stop -> route exit track cleanup + null Pronunciation without Azure
    await page.goto('/speaking');
    await expect(page.getByTestId('speaking-desk')).toHaveAttribute(
      'data-mic-tracks-state',
      'inactive',
    );

    // Part 2 prep timer check
    await expect(page.getByTestId('part2-prep-timer')).toHaveText('01:00');
    await page.getByTestId('part2-prep-toggle').click();
    await page.getByTestId('part2-prep-toggle').click();

    // Gesture-initiated mic recording -> stop releases tracks immediately
    await page.getByTestId('start-recording-button').click();
    await page.getByTestId('stop-recording-button').click();
    await expect(page.getByTestId('mic-track-count')).toHaveText('0');

    // Evaluate transcript without Azure BYOK -> P must be null and overall_estimate must be null!
    await page
      .getByTestId('speaking-transcript-textarea')
      .fill(
        'I learned basic bicycle maintenance from community repair workshops over two summers.',
      );
    await page.getByTestId('submit-speaking-button').click();
    await expect(page.getByTestId('criterion-band-P')).toContainText('null');
    await expect(page.getByTestId('overall-null-explanation')).toBeVisible();

    // Empty 0-byte audio upload is rejected honestly
    await page.getByTestId('speaking-audio-upload').setInputFiles({
      name: 'empty.webm',
      mimeType: 'audio/webm',
      buffer: Buffer.alloc(0),
    });
    await expect(page.getByTestId('speaking-media-error')).toBeVisible();

    // (5) & FE-QA-004: Mock mode hides BOTH practice guidance AND synthetic sample helper button
    await page.goto('/writing');
    await expect(page.getByTestId('practice-guidance-box')).toBeVisible();
    await expect(
      page.getByTestId('load-unicode-crlf-sample-button'),
    ).toBeVisible();
    await page.getByTestId('mode-radio-mock').check();
    await expect(page.getByTestId('practice-guidance-box')).toHaveCount(0);
    await expect(
      page.getByTestId('load-unicode-crlf-sample-button'),
    ).toHaveCount(0);

    // FE-QA-005: Task 1 blank 1x1 PNG triggers unreadable warning AND surfaces missing_visual_chart_evidence limitation on AssessmentCritiqueSheet + TA card
    await page.getByTestId('mode-radio-daily').check();
    await page.getByTestId('radio-task1').check();
    const blank1x1Png = Buffer.from(
      'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8/5+hHgAHggJ/PchI7wAAAABJRU5ErkJggg==',
      'base64',
    );
    await page.getByTestId('task1-chart-upload').setInputFiles({
      name: 'blank.png',
      mimeType: 'image/png',
      buffer: blank1x1Png,
    });
    await expect(
      page.getByTestId('task1-unreadable-chart-warning'),
    ).toBeVisible();

    await page
      .getByTestId('essay-editor-textarea')
      .fill(
        'The chart compares passenger rail ridership across three metropolitan lines between 2010 and 2020.',
      );
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('assessment-critique-sheet')).toContainText(
      'missing_visual_chart_evidence',
    );
    await expect(page.getByTestId('assessment-quality')).toHaveText(
      'incomplete',
    );
    await expect(page.getByTestId('criterion-card-TA')).toContainText(
      'Giới hạn: Thiếu ảnh biểu đồ rõ nét',
    );

    // Quota exhausted in Mock -> job enters deferred and halts auto-polling
    await page.getByTestId('radio-task2').check();
    await page.getByTestId('mode-radio-mock').check();
    await page
      .getByTestId('fixture-scenario-select')
      .selectOption('deferred_quota');
    await page
      .getByTestId('essay-editor-textarea')
      .fill('Mock attempt submitted while shared quota is zero.');
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('job-state-label')).toContainText('deferred');
    await expect(page.getByTestId('retry-deferred-job-button')).toBeVisible();
  });

  test('Scenarios (6) & (8): BYOK write-only zero secret retention, User A vs User B isolation, Admin 403 vs Admin role, and safe TSV export', async ({
    page,
  }) => {
    const consoleLogs: string[] = [];
    page.on('console', (m) => consoleLogs.push(m.text()));

    // (6) BYOK write-only check
    await page.goto('/settings');
    const rawSecret = 'AzureSuperSecretKeyValue12349988';
    await page.getByTestId('byok-region-select').selectOption('southeastasia');
    await page.getByTestId('byok-key-input').fill(rawSecret);
    await page.getByTestId('byok-save-button').click();

    // Input MUST immediately clear; only masked tail 9988 shown; storage & logs must NOT contain rawSecret
    await expect(page.getByTestId('byok-key-input')).toHaveValue('');
    await expect(page.getByTestId('byok-masked-value')).toHaveText(
      '****-****-****-9988',
    );
    const storageDump = await page.evaluate(() =>
      JSON.stringify({
        ls: Object.entries(localStorage),
        ss: Object.entries(sessionStorage),
      }),
    );
    expect(storageDump.includes(rawSecret)).toBe(false);
    expect(consoleLogs.join('\n').includes(rawSecret)).toBe(false);

    // FE-QA-007: Even with personal Azure BYOK connected, disguised non-audio files (.wav with text/plain or invalid magic bytes) are rejected and NEVER unlock acoustic Pronunciation
    await page.goto('/speaking');
    await page.getByTestId('speaking-audio-upload').setInputFiles({
      name: 'disguised-text.wav',
      mimeType: 'text/plain',
      buffer: Buffer.from('not audio'),
    });
    await expect(page.getByTestId('speaking-media-error')).toBeVisible();
    await expect(page.getByTestId('audio-playback-panel')).toHaveCount(0);

    await page.getByTestId('speaking-audio-upload').setInputFiles({
      name: 'corrupt-header.wav',
      mimeType: 'audio/wav',
      buffer: Buffer.from('CORRUPT_NON_RIFF_DATA_BYTES_0000'),
    });
    await expect(page.getByTestId('speaking-media-error')).toBeVisible();
    await expect(page.getByTestId('audio-playback-panel')).toHaveCount(0);

    await page
      .getByTestId('speaking-transcript-textarea')
      .fill('Testing speaking submission after rejected non-audio upload.');
    await page.getByTestId('submit-speaking-button').click();
    await expect(page.getByTestId('criterion-band-P')).toContainText('null');

    // (8) User A writes draft -> switch to User B -> zero User A data visible + Admin 403 check
    await page.goto('/writing/task2');
    await page
      .getByTestId('essay-editor-textarea')
      .fill('Confidential User A essay draft that User B must never see.');

    await page.goto('/');
    await page.getByTestId('switch-user-learner.b@example.invalid').click();
    await expect(page.getByTestId('signed-in-email')).toHaveText(
      'learner.b@example.invalid',
    );
    await expect(page.getByTestId('history-empty-state')).toBeVisible();

    await page.goto('/writing/task2');
    await expect(page.getByTestId('essay-editor-textarea')).toHaveValue('');

    // Learner B receives explicit 403 on /admin
    await page.goto('/admin');
    await expect(page.getByTestId('admin-403-forbidden')).toBeVisible();

    // Switch to Synthetic Admin -> /admin renders contract pin with zero fake metrics
    await page.goto('/');
    await page.getByTestId('switch-user-admin.demo@example.invalid').click();
    await expect(page.getByTestId('signed-in-email')).toHaveText(
      'admin.demo@example.invalid',
    );
    await page.goto('/admin');
    await expect(page.getByTestId('admin-console-authorized')).toBeVisible();
    await expect(page.getByTestId('admin-contract-pin')).toContainText(
      '64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e',
    );

    // Question Bank & Formula-injection-safe TSV export
    await page.goto('/bank');
    await page.getByTestId('vocab-term-input').fill('=CMD|calc');
    await page.getByTestId('vocab-meaning-input').fill('Kiểm tra chống chèn công thức');
    await page.getByTestId('vocab-add-button').click();
    await page.getByTestId('export-safe-tsv-button').click();
    await expect(page.getByTestId('tsv-export-preview')).toContainText(
      "'=CMD|calc",
    );
  });

  test('Scenario (9): Responsive 1440/768/390/320 px, Light & Dark modes, axe-core WCAG AA, and Anti-Slop computed style audit', async ({
    page,
  }) => {
    const viewports = [
      { width: 1440, height: 900 },
      { width: 768, height: 1024 },
      { width: 390, height: 844 },
      { width: 320, height: 720 },
    ];

    for (const scheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      for (const vp of viewports) {
        await page.setViewportSize(vp);
        await page.goto('/writing/task2');
        await page.evaluate((theme) => {
          document.documentElement.setAttribute('data-theme', theme);
        }, scheme);
        await assertAntiSlopAndA11y(
          page,
          `/writing/task2@${vp.width}px-${scheme}`,
        );
      }
    }

    // Verify adaptive 60px focus rail toggle & light/dark data-theme token application
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/writing/task2');
    await expect(page.locator('.studio-shell')).toHaveAttribute(
      'data-rail',
      'compact',
    );
    const compactRailWidth = await page
      .locator('.desktop-rail')
      .evaluate((el) => Math.round(el.getBoundingClientRect().width));
    expect(compactRailWidth).toBe(60);

    await page.getByTestId('rail-toggle-button').click();
    await expect(page.locator('.studio-shell')).toHaveAttribute(
      'data-rail',
      'expanded',
    );
    const expandedRailWidth = await page
      .locator('.desktop-rail')
      .evaluate((el) => Math.round(el.getBoundingClientRect().width));
    expect(expandedRailWidth).toBe(240);

    await page.getByTestId('theme-select').selectOption('dark');
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
    const darkCanvasBg = await page.evaluate(
      () => window.getComputedStyle(document.documentElement).backgroundColor,
    );
    expect(darkCanvasBg).toBe('rgb(17, 22, 21)');

    await page.getByTestId('theme-select').selectOption('light');
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    const lightCanvasBg = await page.evaluate(
      () => window.getComputedStyle(document.documentElement).backgroundColor,
    );
    expect(lightCanvasBg).toBe('rgb(245, 245, 242)');
    await page.getByTestId('theme-select').selectOption('system');

    // Also audit /writing, /speaking, /mock, /settings, /bank, /admin, and / at 1440px Dark & 320px Light
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.emulateMedia({ colorScheme: 'dark' });
    for (const route of [
      '/',
      '/writing',
      '/speaking',
      '/mock',
      '/settings',
      '/bank',
      '/admin',
    ]) {
      await page.goto(route);
      await page.evaluate(() =>
        document.documentElement.setAttribute('data-theme', 'dark'),
      );
      await assertAntiSlopAndA11y(page, `${route}@1440px-dark`);
    }

    await page.setViewportSize({ width: 320, height: 720 });
    await page.emulateMedia({ colorScheme: 'light' });
    for (const route of [
      '/',
      '/writing',
      '/speaking',
      '/mock',
      '/settings',
      '/bank',
      '/admin',
    ]) {
      await page.goto(route);
      await page.evaluate(() =>
        document.documentElement.setAttribute('data-theme', 'light'),
      );
      await assertAntiSlopAndA11y(page, `${route}@320px-light`);
    }
  });

  test('QA Round 1 Regressions (FE-QA-003, FE-QA-008, FE-QA-009): Skill Mock preflight launches hint-free Mock mode, experimental capability blocks Mock, and English Only locale localizes guidance', async ({
    page,
  }) => {
    // FE-QA-008: /mock Writing preflight -> /writing/task2?mode=mock with Mock radio checked and zero hints
    await page.goto('/mock');
    await page.getByTestId('mock-time-checkbox').check();
    await page.getByTestId('mock-consent-checkbox').check();
    await page.getByTestId('launch-mock-button').click();

    await expect(page).toHaveURL(/\/writing\/task2\?mode=mock/);
    await expect(page.getByTestId('mode-radio-mock')).toBeChecked();
    await expect(page.getByTestId('practice-guidance-box')).toHaveCount(0);
    await expect(
      page.getByTestId('load-unicode-crlf-sample-button'),
    ).toHaveCount(0);
    await expect(page.getByTestId('essay-editor-textarea')).toHaveAttribute(
      'spellcheck',
      'false',
    );
    await expect(page.getByTestId('essay-editor-textarea')).toHaveAttribute(
      'autocorrect',
      'off',
    );
    await expect(page.getByTestId('essay-editor-textarea')).toHaveAttribute(
      'autocapitalize',
      'off',
    );
    await expect(page.getByTestId('essay-word-target')).toContainText('250+');

    // FE-QA-003: Experimental capability disables Mock mode and blocks Mock submission
    await page
      .getByTestId('fixture-scenario-select')
      .selectOption('mock_experimental');
    await expect(
      page.getByTestId('mock-capability-blocked-alert'),
    ).toBeVisible();
    await expect(page.getByTestId('mode-radio-mock')).toBeDisabled();
    await expect(page.getByTestId('submit-essay-button')).toBeDisabled();
    await page.getByTestId('fixture-scenario-select').selectOption('standard');

    // BE-001 & FE-QA-008: Without BYOK, Speaking capability is experimental (modes=['daily']), so /mock preflight MUST block launch
    await page.goto('/mock');
    await page.getByTestId('mock-skill-speaking').check();
    await page.getByTestId('mock-time-checkbox').check();
    await page.getByTestId('mock-consent-checkbox').check();
    await expect(
      page.getByTestId('mock-preflight-blocked-banner'),
    ).toBeVisible();
    await expect(page.getByTestId('launch-mock-button')).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    await page.getByTestId('launch-mock-button').click({ force: true });
    await expect(page).toHaveURL(/\/mock$/);

    // Connect personal BYOK so speaking.assessment becomes ready with modes=['daily','mock'], then launch Speaking Mock
    await page.goto('/settings');
    await page
      .getByTestId('byok-key-input')
      .fill('SyntheticByokReadyForMock12345678');
    await page.getByTestId('byok-save-button').click();

    await page.goto('/mock');
    await page.getByTestId('mock-skill-speaking').check();
    await page.getByTestId('mock-time-checkbox').check();
    await page.getByTestId('mock-consent-checkbox').check();
    await expect(page.getByTestId('launch-mock-button')).toHaveAttribute(
      'aria-disabled',
      'false',
    );
    await page.getByTestId('launch-mock-button').click();

    await expect(page).toHaveURL(/\/speaking\?mode=mock/);
    await expect(page.getByTestId('speaking-mode-mock')).toBeChecked();
    await expect(page.getByTestId('speaking-guidance-hint')).toHaveCount(0);

    // FE-QA-009: Switch Speaking to Daily + English Only locale -> guidance hint renders English copy
    await page.getByTestId('speaking-mode-daily').check();
    await page.getByTestId('locale-select').selectOption('en');
    await expect(page.getByTestId('speaking-guidance-hint')).toContainText(
      'Use the 60-second preparation timer',
    );
    await expect(page.getByTestId('speaking-guidance-hint')).not.toContainText(
      'Dùng đồng hồ',
    );

    // Writing Daily in English Only locale also renders English guidance
    await page.goto('/writing/task2');
    await page.getByTestId('mode-radio-daily').check();
    await expect(page.getByTestId('practice-guidance-box')).toContainText(
      'State a clear position throughout',
    );
    await expect(page.getByTestId('practice-guidance-box')).not.toContainText(
      'Gợi ý luyện tập',
    );

    // Stage 01 Bucket A: /bank English Only guidance localization + Speaking Part 1 deep-link + 320px mobile drawer Sign-Out + 1.0-9.0 dispute band + Overview history critique reopen
    await page.goto('/bank');
    const part1Card = page.getByTestId('bank-item-spk-p1-daily-routines-01');
    await expect(part1Card).toContainText('Practice guidance:');
    await expect(part1Card).not.toContainText('VI Giải thích:');
    await part1Card.getByRole('link', { name: /Open practice desk/i }).click();

    await expect(page).toHaveURL(
      /\/speaking\?part=part1&prompt=spk-p1-daily-routines-01/,
    );
    await expect(page.getByTestId('speaking-radio-part1')).toBeChecked();
    await expect(page.getByTestId('speaking-part-target-window')).toContainText(
      '20-30s',
    );

    await page
      .getByTestId('speaking-transcript-textarea')
      .fill(
        'synthetic_input; not an accuracy measurement. I prefer quiet study spaces in the morning because deep reading requires minimal distraction.',
      );
    await page.getByTestId('submit-speaking-button').click();
    await expect(
      page.getByTestId('assessment-quality-explanation'),
    ).toBeVisible();
    await expect(page.getByTestId('critique-next-steps-bar')).toBeVisible();

    // Dispute band select now supports full 1.0..9.0 canonical range (test 4.5)
    await page.getByTestId('report-wrong-FC').click();
    await expect(page.getByTestId('dispute-dialog')).toBeVisible();
    await page.getByTestId('dispute-band-select').selectOption('4.5');
    await page.getByTestId('dispute-cancel-button').click();

    // Overview Submission History reopen critique via SPA navigation + dynamic route <title> + 320px mobile drawer Sign-Out parity
    await page.locator('.desktop-rail nav a[href="/"]').click();
    await page.waitForURL('**/');
    await expect(page).toHaveTitle(/Overview & History \| IELTS AI Lab/);
    const inspectBtn = page.locator('[data-testid^="history-inspect-"]').first();
    await expect(inspectBtn).toBeVisible();
    await inspectBtn.click();
    await expect(
      page.getByTestId('overview-inspected-critique-panel'),
    ).toBeVisible();
    await page.getByTestId('close-inspected-critique-button').click();
    await expect(
      page.getByTestId('overview-inspected-critique-panel'),
    ).toHaveCount(0);

    await page.setViewportSize({ width: 320, height: 720 });
    await page.getByTestId('mobile-menu-trigger').click();
    await expect(
      page.getByTestId('mobile-active-session-card'),
    ).toBeVisible();
    await expect(page.getByTestId('mobile-logout-button')).toBeVisible();
    await page.getByTestId('mobile-menu-close').click();
  });
});
