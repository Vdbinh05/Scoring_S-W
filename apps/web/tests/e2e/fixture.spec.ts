import fs from 'node:fs';
import path from 'node:path';
import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';

const axeOutDir = process.env.LUMIBAND_EVIDENCE_DIR
  ? path.join(process.env.LUMIBAND_EVIDENCE_DIR, 'accessibility')
  : path.resolve(__dirname, '../../../../evidence/accessibility');

test.describe('LumiBand V3 Native Illustrated V2.1 — Fixture E2E & WCAG 2.2 AA Suite', () => {
  test('F01: Public Landing -> Login -> Learning Home -> Studio Isolation & Zero Legacy Shell', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/landing');
    await expect(page.locator('h1')).toContainText('Phòng Nói');
    await expect(
      page.locator('img[src="/lumiband/assets/illustrations/hero-atelier.jpg"]'),
    ).toBeVisible();
    await expect(
      page.locator('[data-mimi-pose="welcome"] img'),
    ).toBeVisible();

    // Protected route without login shows explicit auth gate (V2-06 — zero implicit auto-login!)
    await page.goto('/home');
    await expect(page.getByTestId('protected-route-auth-gate')).toBeVisible();

    // Sign in as provisioned Minh Anh account
    await page.goto('/login');
    await page.getByTestId('login-email-input').fill('minh.anh@lumiband.local');
    await page.getByTestId('login-password-input').fill('LumiBand-Demo-2026!');
    await page.getByTestId('login-submit-button').click();
    await page.waitForURL('**/home');
    await expect(page.getByTestId('overview-signed-in-panel')).toBeVisible();
    await expect(page.getByTestId('signed-in-email')).toHaveText(
      'minh.anh@lumiband.local',
    );

    // Speaking Studio sidebar isolates Speaking links (zero Writing sub-links in rail)
    await page.goto('/speaking/practice');
    await expect(page.locator('.app-sidebar')).toContainText('Phòng thu luyện nói');
    await expect(page.locator('.app-sidebar')).not.toContainText(
      'Phòng thi thử 60 phút',
    );
    await expect(page.locator('[aria-current="page"]')).toHaveCount(1);

    // Writing Studio sidebar isolates Writing links (zero Speaking sub-links in rail)
    await page.goto('/writing/editor');
    await expect(page.locator('.app-sidebar')).toContainText('Bàn viết bài đang mở');
    await expect(page.locator('.app-sidebar')).not.toContainText(
      'Phòng thu luyện nói',
    );
    await expect(page.locator('[aria-current="page"]')).toHaveCount(1);
  });

  test('F02: Writing Split-Pane Durable Save, Reload Recovery, Submit -> Immutable Result, Honest TA=null, and Empty Full Writing Guard (V2-01, V21-01)', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/login');
    await page.getByTestId('login-email-input').fill('minh.anh@lumiband.local');
    await page.getByTestId('login-password-input').fill('LumiBand-Demo-2026!');
    await page.getByTestId('login-submit-button').click();
    await page.waitForURL('**/home');

    // 1. Write Task 2 draft, verify saved_locally, reload page, verify exact restoration
    await page.goto('/writing/editor?task=task2&module=academic&prompt=wt2-urban-transit-01');
    const essay =
      'Electrified rail and bus rapid transit move thousands of commuters cleanly per hour, whereas highway widening triggers induced traffic demand.';
    await page.getByTestId('essay-editor-textarea').fill(essay);
    await expect(page.getByTestId('draft-save-status')).toContainText(
      'Đã lưu trên thiết bị',
    );

    await page.reload();
    await expect(page.getByTestId('essay-editor-textarea')).toHaveValue(essay);

    // Submit and verify materialized immutable Writing result
    const wrtConsent = page.getByTestId('writing-consent-text-checkbox');
    if (!(await wrtConsent.isChecked())) await wrtConsent.check();
    await page.getByTestId('submit-essay-button').click();
    await page.waitForURL('**/writing/result**');
    await expect(page.getByTestId('writing-result-summary-card')).toBeVisible();
    await expect(page.getByTestId('immutable-annotated-essay')).toContainText(
      'Electrified rail and bus rapid transit',
    );

    // 2. Academic Task 1 without visual -> TA=Chưa chấm (null) & overall=Chưa chấm (null)
    await page.goto('/writing/editor?task=task1&module=academic&prompt=wrt-t1-acad-bar');
    await page.getByTestId('toggle-no-visual-button').click();
    await expect(page.getByTestId('missing-visual-mode-banner')).toBeVisible();
    await page
      .getByTestId('essay-editor-textarea')
      .fill(
        'Overall, independent study hours rose across all four university faculties between 2015 and 2025.',
      );
    await expect(page.getByTestId('draft-save-status')).toContainText(
      'Đã lưu trên thiết bị',
    );
    if (!(await wrtConsent.isChecked())) await wrtConsent.check();
    await page.getByTestId('submit-essay-button').click();
    await page.waitForURL('**/writing/result**');
    await expect(page.getByTestId('writing-overall-band-pill')).toContainText(
      'Chưa chấm',
    );
    await expect(page.getByTestId('criterion-card-TA')).toContainText(
      'Chưa chấm',
    );

    // 3. Full Writing: empty submission rejected (V2-01), then both tasks saved & restored across reload (V21-01)
    await page.goto('/writing/mock');
    await page.getByTestId('full-writing-submit-button').click();
    await expect(page.getByTestId('full-writing-rejected-banner')).toBeVisible();

    await page
      .getByTestId('full-writing-textarea')
      .fill('Task 1 bar chart draft saved before browser reload.');
    await expect(page.getByTestId('full-writing-save-status')).toContainText(
      /Đã lưu.*trên thiết bị/,
    );
    await page.getByTestId('full-writing-tab-task2').click();
    await page
      .getByTestId('full-writing-textarea')
      .fill('Task 2 public transport essay draft saved before browser reload.');
    await expect(page.getByTestId('full-writing-save-status')).toContainText(
      /Đã lưu.*trên thiết bị/,
    );

    // Real page reload restores active session, currentTask=task2, and BOTH task drafts!
    await page.reload();
    await expect(page.getByTestId('full-writing-textarea')).toHaveValue(
      'Task 2 public transport essay draft saved before browser reload.',
    );
    await page.getByTestId('full-writing-tab-task1').click();
    await expect(page.getByTestId('full-writing-textarea')).toHaveValue(
      'Task 1 bar chart draft saved before browser reload.',
    );
  });

  test('F03: Speaking Practice WAV Flow (P=null without BYOK), Full Speaking 3-Part Guard, Question Bank CRUD, and Azure Speech F0 Dry-Run BYOK (V2-02, V2-15)', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/login');
    await page.getByTestId('login-email-input').fill('minh.anh@lumiband.local');
    await page.getByTestId('login-password-input').fill('LumiBand-Demo-2026!');
    await page.getByTestId('login-submit-button').click();
    await page.waitForURL('**/home');

    // Full Speaking with 0 recordings rejected (V2-02)
    await page.goto('/speaking/mock');
    await page.getByTestId('full-speaking-submit-button').click();
    await expect(
      page.getByTestId('full-speaking-rejected-banner'),
    ).toBeVisible();

    // Focused Speaking booth -> attach verified WAV -> submit -> P=Chưa chấm (V2-15)
    await page.goto('/speaking/practice');
    await page.getByTestId('generate-demo-wav-button').click();
    await expect(page.getByTestId('speaking-duration-readout')).toContainText(
      '00:0',
    );
    const cAud = page.getByTestId('speaking-consent-audio');
    if (!(await cAud.isChecked())) await cAud.check();
    const cTxt = page.getByTestId('speaking-consent-text');
    if (!(await cTxt.isChecked())) await cTxt.check();
    await page.getByTestId('submit-speaking-button').click();
    await page.waitForURL('**/speaking/result**');
    await expect(
      page.getByTestId('speaking-result-summary-card'),
    ).toBeVisible();
    await expect(page.getByTestId('speaking-criterion-P')).toContainText(
      'Chưa chấm',
    );

    // Question Bank: create custom question
    await page.goto('/question-bank');
    await page.getByTestId('qbank-open-create-modal').click();
    await page
      .getByTestId('qbank-create-title-input')
      .fill('Evening Study Space Essay');
    await page
      .getByTestId('qbank-create-prompt-input')
      .fill(
        'Should universities keep reading libraries open 24 hours a day for students?',
      );
    await page.getByTestId('qbank-create-submit-button').click();
    await expect(page.locator('main')).toContainText(
      'Evening Study Space Essay',
    );

    // Providers: Azure Speech F0 write-only key + dry-run verify (zero live cloud traffic)
    await page.goto('/providers');
    await page
      .getByTestId('byok-key-input')
      .fill('synthetic-f0-dryrun-key-9999');
    await page.getByTestId('byok-save-button').click();
    await expect(page.getByTestId('active-byok-card')).toBeVisible();
    await expect(page.getByTestId('active-byok-card')).toContainText('****');
    await expect(page.getByTestId('active-byok-card')).not.toContainText(
      'synthetic-f0-dryrun-key-9999',
    );
    await page.getByTestId('byok-dry-run-verify-button').click();
    await expect(page.getByTestId('active-byok-card')).toContainText('F0');
  });

  test('F04: Two-Tab Revision Conflict Guard, Injected Storage Failure + Backup, Logout Protection, and Demo vs Account Isolation (V2-04, V2-05, V21-02, V21-03, V21-04)', async ({
    context,
  }) => {
    const tabA = await context.newPage();
    await tabA.setViewportSize({ width: 1440, height: 900 });

    // V21-04: Enter Demo Sandbox first, write a draft, then log in as Minh Anh and confirm zero draft leakage
    await tabA.goto('/login');
    await tabA.getByTestId('login-enter-demo-button').click();
    await tabA.waitForURL('**/home');
    await tabA.goto('/writing/editor?task=task2&module=academic&prompt=wt2-urban-transit-01');
    await tabA
      .getByTestId('essay-editor-textarea')
      .fill('Demo Sandbox strictly isolated draft.');
    await expect(tabA.getByTestId('draft-save-status')).toContainText(
      'Đã lưu trên thiết bị',
    );

    // Log out of Demo Sandbox and sign in as Minh Anh
    await tabA.locator('.app-sidebar button', { hasText: 'Đăng xuất' }).click();
    await tabA.waitForURL('**/login');
    await tabA.getByTestId('login-email-input').fill('minh.anh@lumiband.local');
    await tabA.getByTestId('login-password-input').fill('LumiBand-Demo-2026!');
    await tabA.getByTestId('login-submit-button').click();
    await tabA.waitForURL('**/home');

    await tabA.goto('/writing/editor?task=task2&module=academic&prompt=wt2-urban-transit-01');
    await expect(tabA.getByTestId('essay-editor-textarea')).toHaveValue('');

    // V21-03: Two tabs open the same draft -> Tab B saves newer revision -> Tab A detects conflict & blocks silent overwrite + blocks navigation!
    await tabA.getByTestId('essay-editor-textarea').fill('Tab A base version.');
    await expect(tabA.getByTestId('draft-save-status')).toContainText(
      'Đã lưu trên thiết bị',
    );

    const tabB = await context.newPage();
    await tabB.setViewportSize({ width: 1440, height: 900 });
    await tabB.goto('/writing/editor?task=task2&module=academic&prompt=wt2-urban-transit-01');
    await expect(tabB.getByTestId('essay-editor-textarea')).toHaveValue(
      'Tab A base version.',
    );
    await tabB
      .getByTestId('essay-editor-textarea')
      .fill('Tab B newer saved revision.');
    await expect(tabB.getByTestId('draft-save-status')).toContainText(
      'Đã lưu trên thiết bị',
    );

    // Tab A now receives remote conflict notification or triggers conflict on next edit
    await expect(tabA.getByTestId('multitab-conflict-banner')).toBeVisible();

    // Navigating away while in conflict state MUST open dirty-workspace-guard-dialog (V21-03)!
    await tabA.locator('.app-sidebar a[href="/home"]').first().click();
    await expect(
      tabA.getByTestId('dirty-workspace-guard-dialog'),
    ).toBeVisible();
    await tabA.getByTestId('guard-stay-button').click();
    await tabA.getByTestId('conflict-accept-remote-button').click();
    await expect(tabA.getByTestId('essay-editor-textarea')).toHaveValue(
      'Tab B newer saved revision.',
    );
    await tabB.close();

    // V2-05 & V21-02: Inject storage quota failure -> save_failed banner appears & intentional logout is guarded!
    await tabA.evaluate(() => {
      (
        window as unknown as { __LUMIBAND_INJECT_STORAGE_FAIL?: boolean }
      ).__LUMIBAND_INJECT_STORAGE_FAIL = true;
    });
    await tabA
      .getByTestId('essay-editor-textarea')
      .fill('Unsaved draft during simulated storage failure.');
    await expect(tabA.getByTestId('storage-save-failed-banner')).toBeVisible({
      timeout: 5000,
    });

    await tabA.locator('.app-sidebar button', { hasText: 'Đăng xuất' }).click();
    await expect(
      tabA.getByTestId('dirty-workspace-guard-dialog'),
    ).toBeVisible();
    // Attempting "Save & Logout" while storage is failing must NOT pretend to succeed or log out!
    await tabA.getByTestId('guard-save-proceed-button').click();
    await expect(
      tabA.getByTestId('dirty-workspace-guard-dialog'),
    ).toBeVisible();

    await tabA.evaluate(() => {
      (
        window as unknown as { __LUMIBAND_INJECT_STORAGE_FAIL?: boolean }
      ).__LUMIBAND_INJECT_STORAGE_FAIL = false;
    });
    await tabA.getByTestId('guard-discard-button').click();
    await tabA.waitForURL('**/login');
    await tabA.close();
  });

  test('F05: Automated WCAG 2.2 AA Accessibility Audit (@axe-core/playwright) in Light & Dark Themes', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const scanResults: Array<{
      route: string;
      theme: 'light' | 'dark';
      violationsCount: number;
      violations: unknown[];
    }> = [];

    const scanRoute = async (route: string, theme: 'light' | 'dark') => {
      await page.goto(route);
      await page.locator('main#main-content h1').first().waitFor({ state: 'visible' });
      await page.evaluate((t) => {
        document.documentElement.setAttribute('data-theme', t);
        document.body.classList.add('reduce-motion');
      }, theme);
      const res = await new AxeBuilder({ page })
        .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
        .analyze();
      scanResults.push({
        route,
        theme,
        violationsCount: res.violations.length,
        violations: res.violations.map((v) => ({
          id: v.id,
          impact: v.impact,
          description: v.description,
          nodes: v.nodes.length,
        })),
      });
      expect(
        res.violations,
        `Axe violations on ${route} (${theme}): ${JSON.stringify(res.violations)}`,
      ).toEqual([]);
    };

    await scanRoute('/landing', 'light');
    await scanRoute('/landing', 'dark');
    await scanRoute('/login', 'light');

    // Authenticate for protected workspace axe scans
    await page.goto('/login');
    await page.getByTestId('login-email-input').fill('minh.anh@lumiband.local');
    await page.getByTestId('login-password-input').fill('LumiBand-Demo-2026!');
    await page.getByTestId('login-submit-button').click();
    await page.waitForURL('**/home');

    for (const protectedRoute of [
      '/home',
      '/speaking/practice',
      '/writing/editor',
      '/question-bank',
      '/providers',
    ]) {
      await scanRoute(protectedRoute, 'light');
      await scanRoute(protectedRoute, 'dark');
      if (protectedRoute === '/speaking/practice') {
        const activeSidebarStyle = await page
          .locator('a.sidebar-link.is-active')
          .first()
          .evaluate((el) => {
            const cs = window.getComputedStyle(el);
            return { bg: cs.backgroundColor, fg: cs.color };
          });
        expect(activeSidebarStyle.bg).toBe('rgb(184, 53, 29)');
        expect(activeSidebarStyle.fg).toBe('rgb(255, 255, 255)');
        await page.screenshot({
          path: path.resolve(
            __dirname,
            '../../../../review/visual-comparison/v3-rebuild/15b-dark-theme-speaking-practice-1440x900.png',
          ),
        });
      }
      if (protectedRoute === '/home') {
        await page.screenshot({
          path: path.resolve(
            __dirname,
            '../../../../review/visual-comparison/v3-rebuild/15-dark-theme-home-1440x900.png',
          ),
        });
      }
    }

    fs.mkdirSync(axeOutDir, { recursive: true });
    fs.writeFileSync(
      path.join(axeOutDir, 'axe-wcag22aa-scan.json'),
      JSON.stringify(
        {
          scannedAtIso: new Date().toISOString(),
          totalScans: scanResults.length,
          totalViolations: scanResults.reduce(
            (acc, r) => acc + r.violationsCount,
            0,
          ),
          scans: scanResults,
        },
        null,
        2,
      ),
    );
  });
});
