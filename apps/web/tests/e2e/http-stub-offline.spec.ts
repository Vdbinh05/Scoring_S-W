import { expect, test } from '@playwright/test';

const TEST_USER_A = {
  user_id: '01939b10-4a00-7000-8000-000000000071',
  email: 'learner1@example.invalid',
  display_name: 'Learner One',
  locale: 'vi' as const,
};

const TEST_ADMIN_PREFIX_LEARNER = {
  user_id: '01939b10-4a00-7000-8000-000000000079',
  email: 'admin.student@example.invalid',
  display_name: 'Admin-Prefixed Student (Not Admin)',
  locale: 'vi' as const,
};

test.describe('HTTP-Stub & Offline Browser Remediation Verification (Zero Live Backend Claims)', () => {
  test('shows honest unavailable banner without fixture fallback and announces localized Vietnamese error when API is unreachable', async ({
    page,
  }) => {
    await page.goto('/writing/task2');

    await expect(page.getByTestId('live-api-unavailable-banner')).toBeVisible();
    await expect(page.getByTestId('fixture-mode-banner')).toHaveCount(0);

    await page
      .getByTestId('essay-editor-textarea')
      .fill('Testing localized network error announcement while offline.');
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('live-announcer-assertive')).toContainText(
      'Không thể kết nối',
    );
    await expect(
      page.getByTestId('live-announcer-assertive'),
    ).not.toContainText('Failed to fetch');
    await expect(page.getByTestId('submission-error-banner')).toContainText(
      'Không thể kết nối',
    );
  });

  test('BE-001 & INT-005: gates Mock preflight on /mock and disables Task 1 live submit on /writing while preserving local practice', async ({
    page,
  }) => {
    let submissionPosts = 0;

    await page.route('**/api/v1/capabilities', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          contract_version: 'sw-api-v1',
          features: [
            {
              id: 'writing.task2.scoring',
              skill: 'writing',
              task: 'task2',
              status: 'experimental',
              reason: 'Mock closed until verified calibration artifact exists.',
              modes: ['daily', 'advanced'],
            },
            {
              id: 'writing.task1.scoring',
              skill: 'writing',
              task: 'task1',
              status: 'unavailable',
              reason: 'Writing Task 1 live scoring is feature-gated in v1.',
              modes: ['daily', 'advanced'],
            },
          ],
          providers: [],
        }),
      });
    });

    await page.route('**/api/v1/auth/me', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          user: TEST_USER_A,
          csrf_token: 'csrf_gate_test_1',
          expires_at: '2026-12-31T23:59:59Z',
        }),
      });
    });

    await page.route('**/api/v1/submissions', async (route) => {
      submissionPosts += 1;
      await route.fulfill({ status: 403, json: { error: { code: 'feature_unavailable', message: 'Gated', retryable: false, request_id: 'r1' } } });
    });

    // 1. /mock preflight MUST NOT launch Mock when capability is not ready+mock
    await page.goto('/mock');
    await page.getByTestId('mock-time-checkbox').check();
    await page.getByTestId('mock-consent-checkbox').check();
    const launchBtn = page.getByTestId('launch-mock-button');
    await expect(launchBtn).toHaveAttribute('aria-disabled', 'true');
    await launchBtn.click({ force: true });
    await expect(page).toHaveURL(/\/mock$/);

    // 2. Direct URL /writing/task2?mode=mock blocks Mock radio & submit
    await page.goto('/writing/task2?mode=mock');
    await expect(page.getByTestId('mock-capability-blocked-alert')).toBeVisible();
    await expect(page.getByTestId('mode-radio-mock')).toBeDisabled();
    await expect(page.getByTestId('submit-essay-button')).toBeDisabled();

    // 3. /writing Task 1 Daily disables live submit button (0 POSTs) while preserving local practice editor & word counter
    await page.goto('/writing');
    await page.getByTestId('radio-task1').check();
    await page.getByTestId('mode-radio-daily').check();
    await page
      .getByTestId('essay-editor-textarea')
      .fill('Local Task 1 practice summary of municipal water consumption.');
    await expect(page.getByTestId('essay-word-count')).toHaveText('9');
    await expect(page.getByTestId('task-capability-blocked-alert')).toBeVisible();
    await expect(page.getByTestId('submit-essay-button')).toBeDisabled();
    expect(submissionPosts).toBe(0);
  });

  test('FE-001, FE-005, FE-006: fail-closed consent sync across Settings/Writing/reload, empty cleared draft persistence, edited CRLF preservation, single aria-current="page", and lang="en" passages', async ({
    context,
  }) => {
    const submittedBodies: Array<Record<string, unknown>> = [];

    await context.route('**/api/v1/**', async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname === '/api/v1/capabilities') {
        return route.fulfill({
          status: 200,
          json: {
            contract_version: 'sw-api-v1',
            features: [
              {
                id: 'writing.task2.scoring',
                skill: 'writing',
                task: 'task2',
                status: 'ready',
                reason: 'Stub ready',
                modes: ['daily', 'advanced'],
              },
            ],
            providers: [
              {
                provider_id: 'deterministic-synthetic-stub',
                modality: 'text',
                status: 'experimental',
                reason: 'Local stub',
                requires_cloud_consent: false,
                supports_byok: false,
              },
            ],
          },
        });
      }
      if (url.pathname === '/api/v1/auth/me') {
        return route.fulfill({
          status: 200,
          json: {
            user: TEST_USER_A,
            csrf_token: 'csrf_consent_1',
            expires_at: '2026-12-31T23:59:59Z',
          },
        });
      }
      if (url.pathname === '/api/v1/auth/csrf') {
        return route.fulfill({
          status: 200,
          json: { csrf_token: 'csrf_consent_1' },
        });
      }
      if (url.pathname === '/api/v1/submissions') {
        const body = route.request().postDataJSON() as Record<string, unknown>;
        submittedBodies.push(body);
        return route.fulfill({
          status: 201,
          json: { submission_id: 'sub-crlf-1' },
        });
      }
      if (url.pathname === '/api/v1/assessments') {
        return route.fulfill({
          status: 202,
          json: { assessment_id: 'ass-crlf-1', job_id: 'job-crlf-1' },
        });
      }
      if (url.pathname === '/api/v1/jobs/job-crlf-1') {
        return route.fulfill({
          status: 200,
          json: {
            job_id: 'job-crlf-1',
            assessment_id: 'ass-crlf-1',
            state: 'succeeded',
            reason_code: null,
          },
        });
      }
      if (url.pathname === '/api/v1/assessments/ass-crlf-1') {
        const lastAnswer = String(submittedBodies.at(-1)?.answer ?? '');
        const cps = Array.from(lastAnswer);
        const quote = 'Vie\u0323\u0302t Nam 🌍';
        const qLen = Array.from(quote).length;
        let start = 0;
        for (let i = 0; i <= cps.length - qLen; i++) {
          if (cps.slice(i, i + qLen).join('') === quote) {
            start = i;
            break;
          }
        }
        return route.fulfill({
          status: 200,
          json: {
            assessment_id: 'ass-crlf-1',
            submission_id: 'sub-crlf-1',
            quality: 'provisional',
            overall_estimate: 6.5,
            criteria: [
              { code: 'TR', band: 6.5, rationale: 'Relevant.' },
              { code: 'CC', band: 6.5, rationale: 'Coherent.' },
              { code: 'LR', band: 6.5, rationale: 'Lexis.' },
              { code: 'GRA', band: 6.5, rationale: 'Grammar.' },
            ],
            evidence: [
              {
                id: 'ev-lr-1',
                kind: 'text',
                criterion: 'LR',
                quote,
                start,
                end: start + qLen,
              },
            ],
            limitations: [
              { code: 'single_task_scope_only', message: 'Single task.' },
            ],
            versions: {
              rubric: 'v1',
              protocol: 'v1',
              model: 'stub',
              calibration: null,
            },
          },
        });
      }
      return route.fulfill({ status: 404, json: { error: { code: 'not_found', message: 'Not found', retryable: false, request_id: 'r404' } } });
    });

    const page = await context.newPage();
    await page.setViewportSize({ width: 1440, height: 900 });

    // FE-001: Starts fail-closed (false) in Settings and Writing
    await page.goto('/settings');
    const settingToggle = page.getByRole('checkbox', {
      name: /Cho phép mặc định|Default-enable cloud processing/,
    });
    await expect(settingToggle).not.toBeChecked();
    await settingToggle.check();
    await expect(settingToggle).toBeChecked();
    await settingToggle.uncheck();
    await expect(settingToggle).not.toBeChecked();

    await page.locator('nav:visible a[href="/writing/task2"]').first().click();
    await page.waitForURL('**/writing/task2');
    await expect(page.getByTestId('cloud-consent-checkbox')).not.toBeChecked();

    // FE-006: Strictly ONE aria-current="page" in primary desktop nav AND lang="en" on English prompt
    const currentHrefs = await page
      .locator('.desktop-rail nav [aria-current="page"]')
      .evaluateAll((els) => els.map((el) => el.getAttribute('href')));
    expect(currentHrefs).toEqual(['/writing/task2']);
    await expect(page.getByTestId('prompt-textarea')).toHaveAttribute(
      'lang',
      'en',
    );

    // FE-005: Autosaved draft cleared via keyboard stays empty after reload
    const editor = page.getByTestId('essay-editor-textarea');
    await editor.fill(
      'synthetic_input; not an accuracy measurement. Temporary draft to clear.',
    );
    await page.reload();
    await expect(editor).toBeEnabled();
    await expect(editor).toHaveValue(
      'synthetic_input; not an accuracy measurement. Temporary draft to clear.',
    );
    await editor.clear();
    expect(await editor.inputValue()).toBe('');
    await page.reload();
    await expect(editor).toBeEnabled();
    await expect(editor).toHaveValue('');

    // FE-005 (CRLF + NFD + emoji after edit) & FE-001 wire consent.cloud_text === false
    const rawTxt =
      'synthetic_input; not an accuracy measurement\r\n' +
      'In Vie\u0323\u0302t Nam 🌍, public transit reduces congestion.\r\n' +
      'Second paragraph.';
    const rawFileInput = page.getByTestId('load-raw-txt-input');
    await expect(rawFileInput).toBeEnabled();
    await rawFileInput.setInputFiles({
      name: 'crlf-sample.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(rawTxt, 'utf8'),
    });
    await expect(editor).toHaveValue(/Second paragraph\./);
    // Append text in textarea without destroying existing CRLF!
    await editor.focus();
    await page.keyboard.press('Control+End');
    await page.keyboard.type(' Extra edited words.');

    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('assessment-critique-sheet')).toBeVisible();
    await expect(page.getByTestId('evidence-mismatch-alert')).toHaveCount(0);

    expect(submittedBodies).toHaveLength(1);
    expect(
      (submittedBodies[0]?.consent as { cloud_text?: boolean })?.cloud_text,
    ).toBe(false);
    expect(String(submittedBodies[0]?.answer ?? '')).toContain('\r\n');
    expect(String(submittedBodies[0]?.answer ?? '')).toContain(
      'Vie\u0323\u0302t Nam 🌍',
    );

    // FE-006: Check lang="en" on /speaking and /bank English passages in vi locale
    await page.goto('/speaking');
    await expect(page.locator('[lang="en"]').first()).toBeVisible();
    await page.goto('/bank');
    await expect(page.locator('[lang="en"]').first()).toBeVisible();
  });

  test('INT-001, INT-007, INT-008: handles malformed 200 JSON, cross-origin 422 payload_too_large, transient 409 result_not_ready recovery, and parked deferred config hold', async ({
    page,
  }) => {
    let subAttempt = 0;
    let jobCalls = 0;
    let assGetCalls = 0;
    let jobMode: 'deferred_hold' | 'succeeded_409_then_200' = 'deferred_hold';

    await page.route('**/api/v1/capabilities', async (route) =>
      route.fulfill({
        status: 200,
        json: {
          contract_version: 'sw-api-v1',
          features: [
            {
              id: 'writing.task2.scoring',
              skill: 'writing',
              task: 'task2',
              status: 'ready',
              reason: 'Ready',
              modes: ['daily', 'advanced'],
            },
          ],
          providers: [],
        },
      }),
    );

    await page.route('**/api/v1/auth/me', async (route) =>
      route.fulfill({
        status: 200,
        json: {
          user: TEST_USER_A,
          csrf_token: 'csrf_resilience_1',
          expires_at: '2026-12-31T23:59:59Z',
        },
      }),
    );

    await page.route('**/api/v1/auth/csrf', async (route) =>
      route.fulfill({
        status: 200,
        json: { csrf_token: 'csrf_resilience_1' },
      }),
    );

    const seenSubmissionIdempKeys: string[] = [];
    await page.route('**/api/v1/submissions', async (route) => {
      subAttempt += 1;
      seenSubmissionIdempKeys.push(
        route.request().headers()['idempotency-key'] ?? '',
      );
      if (subAttempt === 1) {
        // Malformed 200 OK body!
        return route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: '{"submission_id": "truncated',
        });
      }
      if (subAttempt === 2) {
        // Cross-origin 422 payload_too_large
        return route.fulfill({
          status: 422,
          json: {
            error: {
              code: 'payload_too_large',
              message: 'Payload exceeds 131072 bytes',
              retryable: false,
              request_id: 'req_big',
            },
          },
        });
      }
      if (subAttempt === 3) {
        // 429 rate_limited with Retry-After header exposed per BE main.py CORSMiddleware
        const reqOrigin = route.request().headers()['origin'] ?? 'http://127.0.0.1:3221';
        return route.fulfill({
          status: 429,
          headers: {
            'Access-Control-Allow-Origin': reqOrigin,
            'Access-Control-Allow-Credentials': 'true',
            'Access-Control-Expose-Headers': 'X-Request-Id, Retry-After',
            'Retry-After': '9',
          },
          json: {
            error: {
              code: 'rate_limited',
              message: 'Provider quota burst window active',
              retryable: true,
              request_id: 'req_429_retry_hint',
            },
          },
        });
      }
      return route.fulfill({
        status: 201,
        json: { submission_id: `sub-${subAttempt}` },
      });
    });

    await page.route('**/api/v1/assessments', async (route) =>
      route.fulfill({
        status: 202,
        json: {
          assessment_id: `ass-${subAttempt}`,
          job_id: `job-${subAttempt}`,
        },
      }),
    );

    await page.route('**/api/v1/jobs/**', async (route) => {
      jobCalls += 1;
      const jobId = route.request().url().split('/').pop()!;
      const num = jobId.split('-')[1];
      if (jobMode === 'deferred_hold') {
        return route.fulfill({
          status: 200,
          json: {
            job_id: jobId,
            assessment_id: `ass-${num}`,
            state: 'deferred',
            reason_code: 'missing_credentials',
            retry_after_seconds: 60,
          },
        });
      }
      return route.fulfill({
        status: 200,
        json: {
          job_id: jobId,
          assessment_id: `ass-${num}`,
          state: 'succeeded',
          reason_code: null,
        },
      });
    });

    await page.route('**/api/v1/assessments/ass-*', async (route) => {
      assGetCalls += 1;
      const assId = route.request().url().split('/').pop()!;
      const num = assId.split('-')[1];
      if (assGetCalls === 1) {
        const reqOrigin = route.request().headers()['origin'] ?? 'http://127.0.0.1:3221';
        return route.fulfill({
          status: 409,
          headers: {
            'Access-Control-Allow-Origin': reqOrigin,
            'Access-Control-Allow-Credentials': 'true',
            'Access-Control-Expose-Headers': 'X-Request-Id, Retry-After',
            'Retry-After': '1',
          },
          json: {
            error: {
              code: 'result_not_ready',
              message: 'Materializing transaction...',
              retryable: true,
              request_id: 'req_409_1',
            },
          },
        });
      }
      return route.fulfill({
        status: 200,
        json: {
          assessment_id: assId,
          submission_id: `sub-${num}`,
          quality: 'provisional',
          overall_estimate: 6.0,
          criteria: [
            { code: 'TR', band: 6.0, rationale: 'OK' },
            { code: 'CC', band: 6.0, rationale: 'OK' },
            { code: 'LR', band: 6.0, rationale: 'OK' },
            { code: 'GRA', band: 6.0, rationale: 'OK' },
          ],
          evidence: [],
          limitations: [{ code: 'single_task_scope_only', message: 'Scoped' }],
          versions: {
            rubric: 'v1',
            protocol: 'v1',
            model: 'stub',
            calibration: null,
          },
        },
      });
    });

    await page.goto('/writing/task2');
    const editor = page.getByTestId('essay-editor-textarea');
    const essay = 'synthetic_input; not an accuracy measurement. Resilience test body.';
    await editor.fill(essay);

    // 1. Malformed 200 OK -> invalid_json banner, draft preserved
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('submission-error-banner')).toContainText(
      'invalid_json',
    );
    await expect(editor).toHaveValue(essay);

    // 2. 422 payload_too_large -> structured error banner, draft preserved
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('submission-error-banner')).toContainText(
      'payload_too_large',
    );
    await expect(editor).toHaveValue(essay);

    // 2b. 429 rate_limited + HTTP Retry-After header -> surfaces Retry-After: 9s hint and reuses identical Idempotency-Key
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('submission-error-banner')).toContainText(
      'rate_limited',
    );
    await expect(page.getByTestId('submission-error-banner')).toContainText(
      'Retry-After: 9s',
    );
    await expect(editor).toHaveValue(essay);

    // 3. Deferred config hold (missing_credentials) -> parks immediately (jobCalls === 1, no spin) and reuses same Idempotency-Key
    await page.getByTestId('submit-essay-button').click();
    expect(seenSubmissionIdempKeys[3]).toBe(seenSubmissionIdempKeys[2]);
    await expect(page.getByTestId('job-state-label')).toContainText('deferred');
    expect(jobCalls).toBe(1);
    await page.waitForTimeout(1600);
    expect(jobCalls).toBe(1);

    // 4. Switch to succeeded + transient 409 result_not_ready -> recovers automatically to 200 critique sheet!
    jobMode = 'succeeded_409_then_200';
    await editor.fill(essay + ' Second run.');
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('assessment-critique-sheet')).toBeVisible({
      timeout: 6000,
    });
    expect(assGetCalls).toBe(2);
  });

  test('INT-002, FE-003, FE-004, INT-004: honest failed logout recovery, scoped wipe preserving sentinels, late getUserMedia track stop on exit, and zero email-prefix admin heuristic', async ({
    page,
  }) => {
    let logoutShouldFail = true;

    await page.route('**/api/v1/capabilities', async (route) =>
      route.fulfill({
        status: 200,
        json: { contract_version: 'sw-api-v1', features: [], providers: [] },
      }),
    );

    await page.route('**/api/v1/auth/me', async (route) =>
      route.fulfill({
        status: 200,
        json: {
          user: TEST_ADMIN_PREFIX_LEARNER,
          csrf_token: 'csrf_admin_pref_1',
          expires_at: '2026-12-31T23:59:59Z',
        },
      }),
    );

    await page.route('**/api/v1/auth/csrf', async (route) =>
      route.fulfill({
        status: 200,
        json: { csrf_token: 'csrf_fresh_retry_2' },
      }),
    );

    await page.route('**/api/v1/admin/providers', async (route) =>
      route.fulfill({
        status: 403,
        json: {
          error: {
            code: 'forbidden',
            message: 'Administrator role is required.',
            retryable: false,
            request_id: 'r_adm_403',
          },
        },
      }),
    );

    await page.route('**/api/v1/auth/logout', async (route) => {
      if (logoutShouldFail) {
        return route.fulfill({
          status: 503,
          json: {
            error: {
              code: 'service_unavailable',
              message: 'Auth DB temporarily unreachable',
              retryable: true,
              request_id: 'r_lo_503',
            },
          },
        });
      }
      return route.fulfill({
        status: 200,
        json: { status: 'logged_out' },
      });
    });

    // INT-004: Even though email starts with "admin.student@...", BE /api/v1/admin/providers returns 403 -> MUST NOT unlock admin console!
    await page.goto('/admin');
    await expect(page.getByTestId('admin-403-forbidden')).toBeVisible();
    await expect(page.getByTestId('admin-console-authorized')).toHaveCount(0);

    // FE-004: Late getUserMedia resolution after leaving /speaking MUST call track.stop() immediately!
    await page.goto('/speaking');
    await page.evaluate(() => {
      const win = window as unknown as {
        __lateTrackStopped?: boolean;
        __resolveLateMic?: () => void;
      };
      win.__lateTrackStopped = false;
      navigator.mediaDevices.getUserMedia = () =>
        new Promise<MediaStream>((resolve) => {
          win.__resolveLateMic = () => {
            const fakeTrack = {
              readyState: 'live',
              stop() {
                this.readyState = 'ended';
                win.__lateTrackStopped = true;
              },
            };
            resolve({
              getTracks: () => [fakeTrack],
            } as unknown as MediaStream);
          };
        });
    });

    await page.getByTestId('start-recording-button').click();
    // Navigate away BEFORE getUserMedia resolves
    await page.locator('nav:visible a[href="/settings"]').first().click();
    await page.waitForURL('**/settings');
    const stoppedAfterExit = await page.evaluate(async () => {
      const win = window as unknown as {
        __lateTrackStopped?: boolean;
        __resolveLateMic?: () => void;
      };
      win.__resolveLateMic?.();
      await new Promise((r) => setTimeout(r, 50));
      return Boolean(win.__lateTrackStopped);
    });
    expect(stoppedAfterExit).toBe(true);

    // FE-003: Seed User B sentinel + external app sentinel, then wipe current user in /settings -> sentinels MUST survive!
    await page.evaluate((currentUid) => {
      localStorage.setItem('external_app:sentinel_key', 'SURVIVE_1');
      localStorage.setItem(
        'ielts_ai_lab:v1:draft:user_B_other:writing:task2:p1',
        JSON.stringify({ version: 1, userId: 'user_B_other', promptId: 'p1', answerText: 'User B essay', expiresAtMs: Date.now() + 999999 }),
      );
      localStorage.setItem(
        `ielts_ai_lab:v1:draft:${encodeURIComponent(currentUid)}:writing:task2:p1`,
        JSON.stringify({ version: 1, userId: currentUid, promptId: 'p1', answerText: 'Current user essay', expiresAtMs: Date.now() + 999999 }),
      );
    }, TEST_ADMIN_PREFIX_LEARNER.user_id);

    await page.getByTestId('open-delete-dialog-button').click();
    await page.getByTestId('confirm-delete-button').click();

    const surviving = await page.evaluate((currentUid) => ({
      external: localStorage.getItem('external_app:sentinel_key'),
      userB: localStorage.getItem(
        'ielts_ai_lab:v1:draft:user_B_other:writing:task2:p1',
      ),
      currentWiped: localStorage.getItem(
        `ielts_ai_lab:v1:draft:${encodeURIComponent(currentUid)}:writing:task2:p1`,
      ),
    }), TEST_ADMIN_PREFIX_LEARNER.user_id);

    expect(surviving.external).toBe('SURVIVE_1');
    expect(surviving.userB).not.toBeNull();
    expect(surviving.currentWiped).toBeNull();

    // INT-002: Seed a draft, trigger failed logout (503) -> MUST show unconfirmed logout error, preserve draft, and retry logout cleanly!
    await page.evaluate((currentUid) => {
      localStorage.setItem(
        `ielts_ai_lab:v1:draft:${encodeURIComponent(currentUid)}:writing:task2:p1`,
        JSON.stringify({ version: 1, userId: currentUid, promptId: 'p1', answerText: 'Draft preserved on failed logout', expiresAtMs: Date.now() + 999999 }),
      );
    }, TEST_ADMIN_PREFIX_LEARNER.user_id);

    await page.getByTestId('logout-button').click();
    await expect(page.getByTestId('logout-error-banner')).toBeVisible();
    await expect(page.getByTestId('guest-session-card')).toHaveCount(0);

    const draftStillThere = await page.evaluate(
      (currentUid) =>
        localStorage.getItem(
          `ielts_ai_lab:v1:draft:${encodeURIComponent(currentUid)}:writing:task2:p1`,
        ),
      TEST_ADMIN_PREFIX_LEARNER.user_id,
    );
    expect(draftStillThere).not.toBeNull();

    // Retry logout when server recovers -> wipes current user's draft and transitions to guest-session-card!
    logoutShouldFail = false;
    await page.getByTestId('retry-logout-button').click();
    await expect(page.getByTestId('guest-session-card')).toBeVisible();
  });

  test('FE-002, FE-001, INT-002, INT-003: late Essay A response never bleeds into Essay B, dispute reported_band mutation rotates Idempotency-Key without 409, and multi-tab consent/logout sync immediately', async ({
    context,
  }) => {
    let signedIn = true;
    let subCount = 0;
    let releaseEssayAJob: (() => void) | null = null;
    const disputeKeyPayloads = new Map<string, string>();
    const disputeKeysSeen: string[] = [];

    await context.route('**/api/v1/**', async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname === '/api/v1/capabilities') {
        return route.fulfill({
          status: 200,
          json: {
            contract_version: 'sw-api-v1',
            features: [
              {
                id: 'writing.task2.scoring',
                skill: 'writing',
                task: 'task2',
                status: 'ready',
                reason: 'Stub ready',
                modes: ['daily', 'advanced'],
              },
              {
                id: 'disputes.intake',
                skill: 'platform',
                task: null,
                status: 'ready',
                reason: 'Stub ready',
                modes: [],
              },
            ],
            providers: [
              {
                provider_id: 'deterministic-synthetic-stub',
                modality: 'text',
                status: 'experimental',
                reason: 'Local stub',
                requires_cloud_consent: false,
                supports_byok: false,
              },
            ],
          },
        });
      }
      if (url.pathname === '/api/v1/auth/me') {
        if (!signedIn) {
          return route.fulfill({
            status: 401,
            json: {
              error: {
                code: 'unauthenticated',
                message: 'Signed out',
                retryable: false,
                request_id: 'r_me_401',
              },
            },
          });
        }
        return route.fulfill({
          status: 200,
          json: {
            user: TEST_USER_A,
            csrf_token: 'csrf_multitab_1',
            expires_at: '2026-12-31T23:59:59Z',
          },
        });
      }
      if (url.pathname === '/api/v1/auth/csrf') {
        return route.fulfill({
          status: 200,
          json: { csrf_token: 'csrf_multitab_1' },
        });
      }
      if (url.pathname === '/api/v1/auth/logout') {
        signedIn = false;
        return route.fulfill({
          status: 200,
          json: { status: 'logged_out' },
        });
      }
      if (url.pathname === '/api/v1/submissions') {
        subCount += 1;
        return route.fulfill({
          status: 201,
          json: { submission_id: subCount === 1 ? 'sub-A' : 'sub-B' },
        });
      }
      if (url.pathname === '/api/v1/assessments' && route.request().method() === 'POST') {
        const body = route.request().postDataJSON() as { submission_id: string };
        const tag = body.submission_id === 'sub-A' ? 'A' : 'B';
        return route.fulfill({
          status: 202,
          json: { assessment_id: `ass-${tag}`, job_id: `job-${tag}` },
        });
      }
      if (url.pathname === '/api/v1/jobs/job-A') {
        await new Promise<void>((resolve) => {
          releaseEssayAJob = resolve;
        });
        return route.fulfill({
          status: 200,
          json: {
            job_id: 'job-A',
            assessment_id: 'ass-A',
            state: 'succeeded',
            reason_code: null,
          },
        });
      }
      if (url.pathname === '/api/v1/jobs/job-B') {
        return route.fulfill({
          status: 200,
          json: {
            job_id: 'job-B',
            assessment_id: 'ass-B',
            state: 'succeeded',
            reason_code: null,
          },
        });
      }
      if (url.pathname === '/api/v1/assessments/ass-A') {
        return route.fulfill({
          status: 200,
          json: {
            assessment_id: 'ass-A',
            submission_id: 'sub-A',
            quality: 'provisional',
            overall_estimate: 5.0,
            criteria: [
              { code: 'TR', band: 5.0, rationale: 'Essay A stale result' },
              { code: 'CC', band: 5.0, rationale: 'Essay A' },
              { code: 'LR', band: 5.0, rationale: 'Essay A' },
              { code: 'GRA', band: 5.0, rationale: 'Essay A' },
            ],
            evidence: [],
            limitations: [{ code: 'single_task_scope_only', message: 'Scoped' }],
            versions: { rubric: 'v1', protocol: 'v1', model: 'stub', calibration: null },
          },
        });
      }
      if (url.pathname === '/api/v1/assessments/ass-B') {
        return route.fulfill({
          status: 200,
          json: {
            assessment_id: 'ass-B',
            submission_id: 'sub-B',
            quality: 'provisional',
            overall_estimate: 7.0,
            criteria: [
              { code: 'TR', band: 7.0, rationale: 'Essay B bound result' },
              { code: 'CC', band: 7.0, rationale: 'Essay B' },
              { code: 'LR', band: 7.0, rationale: 'Essay B' },
              { code: 'GRA', band: 7.0, rationale: 'Essay B' },
            ],
            evidence: [],
            limitations: [{ code: 'single_task_scope_only', message: 'Scoped' }],
            versions: { rubric: 'v1', protocol: 'v1', model: 'stub', calibration: null },
          },
        });
      }
      if (url.pathname === '/api/v1/assessments/ass-B/disputes') {
        const key = route.request().headers()['idempotency-key'] ?? '';
        const rawBody = route.request().postData() ?? '';
        disputeKeysSeen.push(key);
        const prevBody = disputeKeyPayloads.get(key);
        if (prevBody && prevBody !== rawBody) {
          return route.fulfill({
            status: 409,
            json: {
              error: {
                code: 'idempotency_conflict',
                message: 'Key reused across different dispute bodies!',
                retryable: false,
                request_id: 'r_dsp_409',
              },
            },
          });
        }
        disputeKeyPayloads.set(key, rawBody);
        return route.fulfill({
          status: 201,
          json: {
            dispute_id: `01939b19-0000-7000-8000-00000000000${disputeKeysSeen.length}`,
            status: 'new',
            classification: 'unverified_dispute',
          },
        });
      }
      return route.fulfill({
        status: 404,
        json: { error: { code: 'not_found', message: 'Not found', retryable: false, request_id: 'r404' } },
      });
    });

    const tab1 = await context.newPage();
    await tab1.setViewportSize({ width: 1440, height: 900 });
    await tab1.goto('/writing/task2');

    // 1. Submit slow Essay A on prompt 1
    await tab1
      .getByTestId('essay-editor-textarea')
      .fill('synthetic_input; not an accuracy measurement. Slow Essay A text.');
    await tab1.getByTestId('submit-essay-button').click();

    // Switch to prompt 2 (Essay B) while Essay A job is still in-flight
    const promptSelect = tab1.getByTestId('prompt-select');
    const secondPromptVal = await promptSelect
      .locator('option')
      .nth(1)
      .getAttribute('value');
    expect(secondPromptVal).toBeTruthy();
    await promptSelect.selectOption(secondPromptVal!);

    await tab1
      .getByTestId('essay-editor-textarea')
      .fill('synthetic_input; not an accuracy measurement. Fast Essay B text.');
    await tab1.getByTestId('submit-essay-button').click();

    await expect(tab1.getByTestId('overall-estimate-value')).toContainText(
      'Band 7.0',
    );

    // Release delayed Essay A response -> MUST NEVER bleed into Essay B!
    (releaseEssayAJob as (() => void) | null)?.();
    await tab1.waitForTimeout(300);
    await expect(tab1.getByTestId('overall-estimate-value')).toContainText(
      'Band 7.0',
    );
    await expect(tab1.getByTestId('assessment-critique-sheet')).toContainText(
      'ass-B',
    );
    await expect(
      tab1.getByTestId('assessment-critique-sheet'),
    ).not.toContainText('ass-A');

    // 2. INT-003: Submit dispute #1 with reported_band 7.5, then dispute #2 with same text but reported_band 8.0 -> key rotates, 0 409!
    await tab1.getByTestId('report-wrong-TR').click();
    await tab1.getByTestId('dispute-reason-input').fill('band_comparison');
    await tab1.getByTestId('dispute-band-select').selectOption('7.5');
    await tab1
      .getByTestId('dispute-description-input')
      .fill('Comparing rubric band descriptor carefully.');
    await tab1.getByTestId('dispute-submit-button').click();
    await expect(tab1.getByTestId('dispute-receipt-id')).toBeVisible();
    await tab1.getByTestId('dispute-close-after-receipt').click();

    await tab1.getByTestId('report-wrong-TR').click();
    await tab1.getByTestId('dispute-reason-input').fill('band_comparison');
    await tab1.getByTestId('dispute-band-select').selectOption('8.0');
    await tab1
      .getByTestId('dispute-description-input')
      .fill('Comparing rubric band descriptor carefully.');
    await tab1.getByTestId('dispute-submit-button').click();
    await expect(tab1.getByTestId('dispute-receipt-id')).toBeVisible();
    await tab1.getByTestId('dispute-close-after-receipt').click();

    expect(disputeKeysSeen).toHaveLength(2);
    expect(disputeKeysSeen[0]).not.toBe(disputeKeysSeen[1]);

    // 3. Multi-tab consent & logout sync across Tab 1 and Tab 2
    const tab2 = await context.newPage();
    await tab2.setViewportSize({ width: 1440, height: 900 });
    await tab2.goto('/writing/task2');
    await expect(tab2.getByTestId('cloud-consent-checkbox')).not.toBeChecked();

    await tab1.goto('/settings');
    await tab1.getByTestId('settings-cloud-consent-checkbox').check();
    await expect(tab2.getByTestId('cloud-consent-checkbox')).toBeChecked();

    await tab1.getByTestId('logout-button').click();
    await expect(tab1.getByTestId('guest-session-card')).toBeVisible();
    await expect(tab2.getByTestId('guest-session-card')).toBeVisible();
  });

  test('L-01 & L-02 (FE-002, INT-002): clearing draft or loading new .txt cancels in-flight Essay A poll with zero bleed, and 401 session expiry on submit visibly surfaces submission-error-banner while preserving user draft', async ({
    page,
  }) => {
    let sessionExpired = false;
    let releaseAlphaPoll: (() => void) | null = null;

    await page.route('**/api/v1/capabilities', async (route) =>
      route.fulfill({
        status: 200,
        json: {
          contract_version: 'sw-api-v1',
          features: [
            {
              id: 'writing.task2.scoring',
              skill: 'writing',
              task: 'task2',
              status: 'ready',
              reason: 'Ready',
              modes: ['daily', 'advanced'],
            },
          ],
          providers: [
            {
              provider_id: 'deterministic-synthetic-stub',
              modality: 'text',
              status: 'experimental',
              reason: 'Local stub',
              requires_cloud_consent: false,
              supports_byok: false,
            },
          ],
        },
      }),
    );

    await page.route('**/api/v1/auth/me', async (route) => {
      if (sessionExpired) {
        return route.fulfill({
          status: 401,
          json: {
            error: {
              code: 'unauthenticated',
              message: 'Session expired',
              retryable: false,
              request_id: 'r_exp_me',
            },
          },
        });
      }
      return route.fulfill({
        status: 200,
        json: {
          user: TEST_USER_A,
          csrf_token: 'csrf_l01_l02',
          expires_at: '2026-12-31T23:59:59Z',
        },
      });
    });

    await page.route('**/api/v1/auth/csrf', async (route) =>
      route.fulfill({
        status: 200,
        json: { csrf_token: 'csrf_l01_l02' },
      }),
    );

    await page.route('**/api/v1/submissions', async (route) => {
      if (sessionExpired) {
        return route.fulfill({
          status: 401,
          json: {
            error: {
              code: 'unauthenticated',
              message: 'Invitation session expired.',
              retryable: false,
              request_id: 'r_sub_401',
            },
          },
        });
      }
      return route.fulfill({
        status: 201,
        json: { submission_id: 'sub-alpha-clear' },
      });
    });

    await page.route('**/api/v1/assessments', async (route) =>
      route.fulfill({
        status: 202,
        json: { assessment_id: 'ass-alpha-clear', job_id: 'job-alpha-clear' },
      }),
    );

    await page.route('**/api/v1/jobs/job-alpha-clear', async (route) => {
      await new Promise<void>((resolve) => {
        releaseAlphaPoll = resolve;
      });
      return route.fulfill({
        status: 200,
        json: {
          job_id: 'job-alpha-clear',
          assessment_id: 'ass-alpha-clear',
          state: 'succeeded',
          reason_code: null,
        },
      });
    });

    await page.route('**/api/v1/assessments/ass-alpha-clear', async (route) =>
      route.fulfill({
        status: 200,
        json: {
          assessment_id: 'ass-alpha-clear',
          submission_id: 'sub-alpha-clear',
          quality: 'provisional',
          overall_estimate: 5.5,
          criteria: [
            { code: 'TR', band: 5.5, rationale: 'ALPHA_CLEAR_RACE_3311 rationale' },
            { code: 'CC', band: 5.5, rationale: 'Alpha' },
            { code: 'LR', band: 5.5, rationale: 'Alpha' },
            { code: 'GRA', band: 5.5, rationale: 'Alpha' },
          ],
          evidence: [],
          limitations: [{ code: 'single_task_scope_only', message: 'Scoped' }],
          versions: { rubric: 'v1', protocol: 'v1', model: 'stub', calibration: null },
        },
      }),
    );

    await page.goto('/writing/task2');
    await expect(page.getByTestId('active-session-card')).toBeVisible();

    // L-01: Submit Essay A (ALPHA_CLEAR_RACE_3311), then clear draft & load Essay B .txt BEFORE Essay A poll completes
    const editor = page.getByTestId('essay-editor-textarea');
    await editor.fill(
      'synthetic_input; not an accuracy measurement. ALPHA_CLEAR_RACE_3311 body.',
    );
    await page.getByTestId('submit-essay-button').click();

    await page.getByTestId('clear-draft-button').click();
    await page.getByTestId('load-raw-txt-input').setInputFiles({
      name: 'beta-draft.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(
        'synthetic_input; not an accuracy measurement. BETA_LOADED_TXT_4422 draft.',
        'utf8',
      ),
    });
    await expect(editor).toHaveValue(/BETA_LOADED_TXT_4422/);

    // Release delayed Essay A response -> MUST NOT pop open Essay A critique sheet underneath Essay B!
    (releaseAlphaPoll as (() => void) | null)?.();
    await page.waitForTimeout(400);
    await expect(page.getByTestId('assessment-critique-sheet')).toHaveCount(0);
    await expect(editor).toHaveValue(/BETA_LOADED_TXT_4422/);

    // L-02: Expire server session -> clicking submit MUST surface visible 401 submission-error-banner + assertive live announcement while preserving TEST_USER_A's draft in localStorage!
    sessionExpired = true;
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('submission-error-banner')).toBeVisible();
    await expect(page.getByTestId('submission-error-banner')).toContainText(
      'unauthenticated',
    );
    await expect(page.getByTestId('live-announcer-assertive')).toContainText(
      '401',
    );
    await expect(page.getByTestId('submit-essay-button')).toBeEnabled();

    const preservedUserADraft = await page.evaluate(
      (uid) =>
        localStorage.getItem(
          `ielts_ai_lab:v1:draft:${encodeURIComponent(uid)}:writing:task2:wt2-urban-transit-01`,
        ),
      TEST_USER_A.user_id,
    );
    expect(preservedUserADraft).toContain('BETA_LOADED_TXT_4422');
  });

  test('FE-04B-01: monotonic file-read generation blocks late File.arrayBuffer() on Clear Draft, newer file B, account switch, and unmount while preserving normal CRLF+NFD+emoji bytes', async ({
    context,
  }) => {
    const userB = {
      user_id: '01939b10-4a00-7000-8000-000000000072',
      email: 'learner2@example.invalid',
      display_name: 'Learner Two',
      locale: 'en' as const,
    };
    let activeUser: typeof TEST_USER_A | typeof userB | null = TEST_USER_A;

    await context.route('**/api/v1/**', async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname === '/api/v1/capabilities') {
        return route.fulfill({
          status: 200,
          json: {
            contract_version: 'sw-api-v1',
            features: [
              {
                id: 'writing.task2.scoring',
                skill: 'writing',
                task: 'task2',
                status: 'ready',
                reason: 'Ready',
                modes: ['daily', 'advanced'],
              },
            ],
            providers: [],
          },
        });
      }
      if (url.pathname === '/api/v1/auth/me') {
        if (!activeUser) {
          return route.fulfill({
            status: 401,
            json: {
              error: {
                code: 'unauthenticated',
                message: 'Guest',
                retryable: false,
                request_id: 'r_guest',
              },
            },
          });
        }
        return route.fulfill({
          status: 200,
          json: {
            user: activeUser,
            csrf_token: 'csrf_fe04b01',
            expires_at: '2099-12-31T23:59:59Z',
          },
        });
      }
      if (url.pathname === '/api/v1/auth/csrf') {
        return route.fulfill({
          status: 200,
          json: { csrf_token: 'csrf_fe04b01' },
        });
      }
      if (url.pathname === '/api/v1/auth/logout') {
        activeUser = null;
        return route.fulfill({ status: 200, json: { status: 'logged_out' } });
      }
      if (url.pathname === '/api/v1/auth/login') {
        activeUser = userB;
        return route.fulfill({
          status: 200,
          json: {
            user: userB,
            csrf_token: 'csrf_fe04b01_b',
            expires_at: '2099-12-31T23:59:59Z',
          },
        });
      }
      return route.fulfill({
        status: 404,
        json: {
          error: {
            code: 'not_found',
            message: 'Not found',
            retryable: false,
            request_id: 'r404',
          },
        },
      });
    });

    await context.addInitScript(() => {
      const original = File.prototype.arrayBuffer;
      const held = new Map<string, () => void>();
      (
        window as unknown as { __heldFileReads: Map<string, () => void> }
      ).__heldFileReads = held;
      File.prototype.arrayBuffer = function () {
        if (!this.name.startsWith('held-')) {
          return original.call(this);
        }
        const file = this;
        return new Promise((resolve, reject) => {
          held.set(file.name, () => {
            original
              .call(file)
              .then(resolve, reject)
              .finally(() => held.delete(file.name));
          });
        });
      };
    });

    const page = await context.newPage();
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/writing/task2');
    await expect(page.getByTestId('active-session-card')).toBeVisible();

    const editor = page.getByTestId('essay-editor-textarea');
    const fileInput = page.getByTestId('load-raw-txt-input');

    const pickHeld = async (name: string, body: string) => {
      await fileInput.setInputFiles({
        name,
        mimeType: 'text/plain',
        buffer: Buffer.from(body, 'utf8'),
      });
      await page.waitForFunction(
        (fname) =>
          (
            window as unknown as { __heldFileReads: Map<string, () => void> }
          ).__heldFileReads.has(fname),
        name,
      );
    };

    const releaseHeld = async (name: string) => {
      await page.evaluate((fname) => {
        (
          window as unknown as { __heldFileReads: Map<string, () => void> }
        ).__heldFileReads.get(fname)?.();
      }, name);
      await page.waitForFunction(
        (fname) =>
          !(
            window as unknown as { __heldFileReads: Map<string, () => void> }
          ).__heldFileReads.has(fname),
        name,
      );
      await page.evaluate(
        () =>
          new Promise((r) =>
            requestAnimationFrame(() => requestAnimationFrame(r)),
          ),
      );
    };

    // (a) Hold A -> Clear Draft -> Release A -> stays empty immediately AND after reload
    await editor.fill('synthetic_input; not an accuracy measurement. Initial.');
    await pickHeld(
      'held-a1.txt',
      'synthetic_input; not an accuracy measurement. Stale A1.',
    );
    await page.getByTestId('clear-draft-button').click();
    await expect(editor).toHaveValue('');
    await releaseHeld('held-a1.txt');
    await expect(editor).toHaveValue('');
    await page.reload();
    await expect(editor).toBeEnabled();
    await expect(editor).toHaveValue('');
    await expect(fileInput).toBeEnabled();

    // (b) Hold A -> Select B -> Release B -> Release A -> B stays intact immediately AND after reload
    const textB = 'synthetic_input; not an accuracy measurement. Newer file B.';
    await pickHeld(
      'held-a2.txt',
      'synthetic_input; not an accuracy measurement. Older file A2.',
    );
    await pickHeld('held-b2.txt', textB);
    await releaseHeld('held-b2.txt');
    await expect(editor).toHaveValue(textB);
    await releaseHeld('held-a2.txt');
    await expect(editor).toHaveValue(textB);
    await page.reload();
    await expect(editor).toHaveValue(textB);

    // (c) Control: normal file upload preserves CRLF (\r\n), NFD combining marks, and emoji byte-for-byte
    const exactUnicodeCrlf =
      'synthetic_input; not an accuracy measurement\r\n' +
      'Vie\u0323\u0302t Nam 🌍🚀 ky\u0303 na\u0306ng\r\n' +
      'Line three 📊.';
    await fileInput.setInputFiles({
      name: 'normal-control.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(exactUnicodeCrlf, 'utf8'),
    });
    await expect(editor).toHaveValue(/Line three/);
    const storedExactAnswer = await page.evaluate((uid) => {
      const raw = localStorage.getItem(
        `ielts_ai_lab:v1:draft:${encodeURIComponent(uid)}:writing:task2:wt2-urban-transit-01`,
      );
      return raw ? (JSON.parse(raw) as { answerText: string }).answerText : null;
    }, TEST_USER_A.user_id);
    expect(storedExactAnswer).toBe(exactUnicodeCrlf);

    // (d1) Account switch A -> B while arrayBuffer is pending does not leak A into editor or storage
    await pickHeld(
      'held-account-switch.txt',
      'synthetic_input; not an accuracy measurement. Secret A upload.',
    );
    await page.getByTestId('logout-button').click();
    await expect(page.getByTestId('guest-session-card')).toBeVisible();
    await page.locator('nav:visible a[href="/"]').first().click();
    await page.getByTestId('login-email-input').fill(userB.email);
    await page.getByTestId('login-password-input').fill('Password-UserB-123!');
    await page.getByTestId('login-submit-button').click();
    await expect(page.getByTestId('active-session-card')).toContainText(
      userB.display_name,
    );
    await page.locator('nav:visible a[href="/writing/task2"]').first().click();
    await expect(editor).toHaveValue('');
    await releaseHeld('held-account-switch.txt');
    await expect(editor).toHaveValue('');

    // (d2) Component unmount while arrayBuffer is pending does not leak into storage
    await pickHeld(
      'held-unmount.txt',
      'synthetic_input; not an accuracy measurement. Unmounted upload.',
    );
    await page.locator('nav:visible a[href="/settings"]').first().click();
    await page.waitForURL('**/settings');
    await releaseHeld('held-unmount.txt');

    const leakCheck = await page.evaluate(
      ({ uidA, uidB }) => ({
        a: localStorage.getItem(
          `ielts_ai_lab:v1:draft:${encodeURIComponent(uidA)}:writing:task2:wt2-urban-transit-01`,
        ),
        b: localStorage.getItem(
          `ielts_ai_lab:v1:draft:${encodeURIComponent(uidB)}:writing:task2:wt2-urban-transit-01`,
        ),
      }),
      { uidA: TEST_USER_A.user_id, uidB: userB.user_id },
    );
    expect(leakCheck.a).toBeNull();
    expect(leakCheck.b).toBeNull();
  });

  test('FE-04B-03: request-bound auth session epoch ignores delayed 401 across A->B switch and same-user_id re-login without clearing active CSRF or draft, while honoring current-epoch 401 control', async ({
    page,
  }) => {
    const userB = {
      user_id: '01939b10-4a00-7000-8000-000000000082',
      email: 'reviewer.b@example.invalid',
      display_name: 'Reviewer B',
      locale: 'en' as const,
    };

    let activeSession: { user: typeof TEST_USER_A | typeof userB; csrf: string } | null = {
      user: TEST_USER_A,
      csrf: 'csrf_epoch_A1',
    };
    let loginSeq = 0;
    let csrfGetHits = 0;
    const subRequests: Array<{
      csrf: string;
      answer: string;
      resolve: (status: number, body: unknown) => void;
    }> = [];
    let nextLoginTarget: typeof TEST_USER_A | typeof userB = userB;

    await page.route('**/api/v1/**', async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname === '/api/v1/capabilities') {
        return route.fulfill({
          status: 200,
          json: {
            contract_version: 'sw-api-v1',
            features: [
              {
                id: 'writing.task2.scoring',
                skill: 'writing',
                task: 'task2',
                status: 'ready',
                reason: 'Ready',
                modes: ['daily', 'advanced'],
              },
            ],
            providers: [],
          },
        });
      }
      if (url.pathname === '/api/v1/auth/me') {
        if (!activeSession) {
          return route.fulfill({
            status: 401,
            json: {
              error: {
                code: 'unauthenticated',
                message: 'No active session',
                retryable: false,
                request_id: 'r_me_401',
              },
            },
          });
        }
        return route.fulfill({
          status: 200,
          json: {
            user: activeSession.user,
            csrf_token: activeSession.csrf,
            expires_at: '2099-12-31T23:59:59Z',
          },
        });
      }
      if (url.pathname === '/api/v1/auth/csrf') {
        csrfGetHits += 1;
        return route.fulfill({
          status: 200,
          json: { csrf_token: activeSession?.csrf ?? `csrf_guest_${csrfGetHits}` },
        });
      }
      if (url.pathname === '/api/v1/auth/logout') {
        activeSession = null;
        return route.fulfill({ status: 200, json: { status: 'logged_out' } });
      }
      if (url.pathname === '/api/v1/auth/login') {
        loginSeq += 1;
        activeSession = {
          user: nextLoginTarget,
          csrf: `csrf_login_${loginSeq}`,
        };
        return route.fulfill({
          status: 200,
          json: {
            user: activeSession.user,
            csrf_token: activeSession.csrf,
            expires_at: '2099-12-31T23:59:59Z',
          },
        });
      }
      if (url.pathname === '/api/v1/submissions') {
        const csrf = route.request().headers()['x-csrf-token'] ?? '';
        const body = route.request().postDataJSON() as { answer: string };
        return new Promise<void>((done) => {
          subRequests.push({
            csrf,
            answer: body.answer,
            resolve: (status, payload) => {
              void route.fulfill({ status, json: payload }).then(() => done());
            },
          });
        });
      }
      if (url.pathname === '/api/v1/assessments') {
        return route.fulfill({
          status: 202,
          json: { assessment_id: 'ass-epoch', job_id: 'job-epoch' },
        });
      }
      if (url.pathname === '/api/v1/jobs/job-epoch') {
        return route.fulfill({
          status: 200,
          json: {
            job_id: 'job-epoch',
            assessment_id: 'ass-epoch',
            state: 'deferred',
            reason_code: 'missing_credentials',
          },
        });
      }
      return route.fulfill({ status: 404, json: {} });
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/writing/task2');
    await expect(page.getByTestId('active-session-card')).toContainText(
      TEST_USER_A.display_name,
    );

    const editor = page.getByTestId('essay-editor-textarea');
    await editor.fill('synthetic_input; not an accuracy measurement. User A draft.');
    await page.getByTestId('submit-essay-button').click();
    await expect.poll(() => subRequests.length).toBe(1);
    expect(subRequests[0]?.csrf).toBe('csrf_epoch_A1');

    // 1. A -> B switch while A's submission POST is in-flight
    await page.getByTestId('logout-button').click();
    await expect(page.getByTestId('guest-session-card')).toBeVisible();
    await page.locator('nav:visible a[href="/"]').first().click();
    nextLoginTarget = userB;
    await page.getByTestId('login-email-input').fill(userB.email);
    await page.getByTestId('login-password-input').fill('Password-UserB-123!');
    await page.getByTestId('login-submit-button').click();
    await expect(page.getByTestId('active-session-card')).toContainText(
      userB.display_name,
    );

    await page.locator('nav:visible a[href="/writing/task2"]').first().click();
    const bDraft1 = 'synthetic_input; not an accuracy measurement. User B session 1 draft.';
    await editor.fill(bDraft1);

    // Resolve delayed 401 from Session A
    const csrfHitsBeforeStaleA = csrfGetHits;
    subRequests[0]!.resolve(401, {
      error: {
        code: 'unauthenticated',
        message: 'Stale A session expired',
        retryable: false,
        request_id: 'r_stale_a',
      },
    });
    await page.evaluate(
      () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))),
    );

    await expect(page.getByTestId('active-session-card')).toContainText(
      userB.display_name,
    );
    await expect(page.getByTestId('guest-session-card')).toHaveCount(0);
    await expect(page.getByTestId('submission-error-banner')).toHaveCount(0);
    await expect(editor).toHaveValue(bDraft1);

    // 2. Dispatch User B session 1 POST (proving B's csrf_login_1 was NOT wiped!), then logout B -> re-login SAME user_id B!
    await page.getByTestId('submit-essay-button').click();
    await expect.poll(() => subRequests.length).toBe(2);
    expect(subRequests[1]?.csrf).toBe('csrf_login_1');
    expect(csrfGetHits).toBe(csrfHitsBeforeStaleA);

    await page.getByTestId('logout-button').click();
    await expect(page.getByTestId('guest-session-card')).toBeVisible();
    await page.locator('nav:visible a[href="/"]').first().click();
    nextLoginTarget = userB; // SAME user_id!
    await page.getByTestId('login-email-input').fill(userB.email);
    await page.getByTestId('login-password-input').fill('Password-UserB-123!');
    await page.getByTestId('login-submit-button').click();
    await expect(page.getByTestId('active-session-card')).toContainText(
      userB.display_name,
    );

    await page.locator('nav:visible a[href="/writing/task2"]').first().click();
    const bDraft2 = 'synthetic_input; not an accuracy measurement. Same user B session 2 draft.';
    await editor.fill(bDraft2);

    // Resolve delayed 401 from User B's OLD session 1 -> MUST NOT demote User B's NEW session 2!
    subRequests[1]!.resolve(401, {
      error: {
        code: 'unauthenticated',
        message: 'Old session 1 of user B expired',
        retryable: false,
        request_id: 'r_stale_b1',
      },
    });
    await page.evaluate(
      () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))),
    );

    await expect(page.getByTestId('active-session-card')).toContainText(
      userB.display_name,
    );
    await expect(page.getByTestId('guest-session-card')).toHaveCount(0);
    await expect(page.getByTestId('submission-error-banner')).toHaveCount(0);
    await expect(editor).toHaveValue(bDraft2);

    // 3. CONTROL: Current active session 2 gets 401 -> MUST show expiry banner, transition to guest, and preserve User B's draft!
    activeSession = null;
    await page.getByTestId('submit-essay-button').click();
    await expect.poll(() => subRequests.length).toBe(3);
    expect(subRequests[2]?.csrf).toBe('csrf_login_2');
    subRequests[2]!.resolve(401, {
      error: {
        code: 'unauthenticated',
        message: 'Current session 2 expired',
        retryable: false,
        request_id: 'r_curr_b2',
      },
    });

    await expect(page.getByTestId('guest-session-card')).toBeVisible();
    await expect(page.getByTestId('submission-error-banner')).toBeVisible();
    const savedBDraft2 = await page.evaluate(
      (uid) =>
        localStorage.getItem(
          `ielts_ai_lab:v1:draft:${encodeURIComponent(uid)}:writing:task2:wt2-urban-transit-01`,
        ),
      userB.user_id,
    );
    expect(savedBDraft2).toContain('Same user B session 2 draft.');
  });

  test('FE-04B-02: locks Submit with visible busy reason while current draft POST is in-flight, never auto-submits on edit, isolates A 201 from edited B, and rotates vs reuses Idempotency-Key accurately', async ({
    page,
  }) => {
    const subPosts: Array<{
      idempKey: string;
      answer: string;
      resolve: (status: number, body: unknown) => void;
    }> = [];
    const assessmentSubIds: string[] = [];

    await page.route('**/api/v1/**', async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname === '/api/v1/capabilities') {
        return route.fulfill({
          status: 200,
          json: {
            contract_version: 'sw-api-v1',
            features: [
              {
                id: 'writing.task2.scoring',
                skill: 'writing',
                task: 'task2',
                status: 'ready',
                reason: 'Ready',
                modes: ['daily', 'advanced'],
              },
            ],
            providers: [
              {
                provider_id: 'deterministic-synthetic-stub',
                modality: 'text',
                status: 'experimental',
                reason: 'Stub',
                requires_cloud_consent: false,
                supports_byok: false,
              },
            ],
          },
        });
      }
      if (url.pathname === '/api/v1/auth/me') {
        return route.fulfill({
          status: 200,
          json: {
            user: TEST_USER_A,
            csrf_token: 'csrf_fe04b02',
            expires_at: '2099-12-31T23:59:59Z',
          },
        });
      }
      if (url.pathname === '/api/v1/auth/csrf') {
        return route.fulfill({
          status: 200,
          json: { csrf_token: 'csrf_fe04b02' },
        });
      }
      if (url.pathname === '/api/v1/submissions') {
        const idempKey = route.request().headers()['idempotency-key'] ?? '';
        const body = route.request().postDataJSON() as { answer: string };
        return new Promise<void>((done) => {
          subPosts.push({
            idempKey,
            answer: body.answer,
            resolve: (status, payload) => {
              void route.fulfill({ status, json: payload }).then(() => done());
            },
          });
        });
      }
      if (url.pathname === '/api/v1/assessments' && route.request().method() === 'POST') {
        const body = route.request().postDataJSON() as { submission_id: string };
        assessmentSubIds.push(body.submission_id);
        return route.fulfill({
          status: 202,
          json: {
            assessment_id: `ass-for-${body.submission_id}`,
            job_id: `job-for-${body.submission_id}`,
          },
        });
      }
      if (url.pathname.startsWith('/api/v1/jobs/job-for-')) {
        const subId = url.pathname.replace('/api/v1/jobs/job-for-', '');
        return route.fulfill({
          status: 200,
          json: {
            job_id: `job-for-${subId}`,
            assessment_id: `ass-for-${subId}`,
            state: 'deferred',
            reason_code: 'missing_credentials',
          },
        });
      }
      return route.fulfill({ status: 404, json: {} });
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/writing/task2');
    await expect(page.getByTestId('active-session-card')).toBeVisible();

    const editor = page.getByTestId('essay-editor-textarea');
    const submitBtn = page.getByTestId('submit-essay-button');
    const essayA = 'synthetic_input; not an accuracy measurement. Essay A v1.';
    const essayB = 'synthetic_input; not an accuracy measurement. Essay B v2.';

    // 1. Submit Essay A -> button locks/disables WITH visible human-readable busy reason
    await editor.fill(essayA);
    await submitBtn.click();
    await expect.poll(() => subPosts.length).toBe(1);
    await expect(submitBtn).toBeDisabled();
    await expect(page.getByTestId('submit-busy-reason')).toBeVisible();

    // 2. Edit to Essay B while POST A is in-flight -> NEVER auto-submits B!
    await editor.fill(essayB);
    expect(subPosts).toHaveLength(1);
    await expect(editor).toHaveValue(essayB);

    // 3. Resolve A 201 BEFORE clicking Submit on B -> A's 201 must NOT overwrite B, create assessment for A, or bind B to A's key
    subPosts[0]!.resolve(201, { submission_id: 'sub-A-1' });
    await page.evaluate(
      () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))),
    );
    await expect(editor).toHaveValue(essayB);
    expect(assessmentSubIds).toEqual([]);

    // 4. Click Submit on B -> sends fresh Idempotency-Key distinct from A; simulate 503 then retry identical B -> reuses exact same key!
    await submitBtn.click();
    await expect.poll(() => subPosts.length).toBe(2);
    await expect(submitBtn).toBeDisabled();
    await expect(page.getByTestId('submit-busy-reason')).toBeVisible();
    expect(subPosts[1]!.answer).toBe(essayB);
    expect(subPosts[1]!.idempKey).not.toBe(subPosts[0]!.idempKey);

    subPosts[1]!.resolve(503, {
      error: {
        code: 'service_unavailable',
        message: 'Temporary outage',
        retryable: true,
        request_id: 'r_503_b',
      },
    });
    await expect(page.getByTestId('submission-error-banner')).toBeVisible();
    await expect(submitBtn).toBeEnabled();

    // Retry identical B -> MUST reuse subPosts[1].idempKey!
    await submitBtn.click();
    await expect.poll(() => subPosts.length).toBe(3);
    expect(subPosts[2]!.idempKey).toBe(subPosts[1]!.idempKey);
    subPosts[2]!.resolve(201, { submission_id: 'sub-B-1' });
    await expect(page.getByTestId('job-state-label')).toContainText('deferred');
    expect(assessmentSubIds).toEqual(['sub-B-1']);
  });

  test('FE-06-01 (P1): Clear Draft while Submit awaits held .txt read guarantees 0 POSTs (pointer, form requestSubmit, & keyboard paths), handles .txt read failure cleanly, and preserves valid upload/Draft B positive controls', async ({
    context,
  }) => {
    const capturedSubmissions: Array<{
      idempKey: string;
      answer: string;
    }> = [];
    const capturedAssessments: string[] = [];

    await context.route('**/api/v1/**', async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname === '/api/v1/capabilities') {
        return route.fulfill({
          status: 200,
          json: {
            contract_version: 'sw-api-v1',
            features: [
              {
                id: 'writing.task2.scoring',
                skill: 'writing',
                task: 'task2',
                status: 'ready',
                reason: 'Stub ready',
                modes: ['daily', 'advanced'],
              },
            ],
            providers: [
              {
                provider_id: 'deterministic-synthetic-stub',
                modality: 'text',
                status: 'experimental',
                reason: 'Stub',
                requires_cloud_consent: false,
                supports_byok: false,
              },
            ],
          },
        });
      }
      if (url.pathname === '/api/v1/auth/me') {
        return route.fulfill({
          status: 200,
          json: {
            user: TEST_USER_A,
            csrf_token: 'csrf_fe06_01',
            expires_at: '2099-12-31T23:59:59Z',
          },
        });
      }
      if (url.pathname === '/api/v1/auth/csrf') {
        return route.fulfill({
          status: 200,
          json: { csrf_token: 'csrf_fe06_01' },
        });
      }
      if (url.pathname === '/api/v1/submissions') {
        const body = route.request().postDataJSON() as { answer: string };
        const idempKey = route.request().headers()['idempotency-key'] ?? '';
        capturedSubmissions.push({ idempKey, answer: body.answer });
        return route.fulfill({
          status: 201,
          json: { submission_id: `sub-fe0601-${capturedSubmissions.length}` },
        });
      }
      if (
        url.pathname === '/api/v1/assessments' &&
        route.request().method() === 'POST'
      ) {
        const body = route.request().postDataJSON() as {
          submission_id: string;
        };
        capturedAssessments.push(body.submission_id);
        return route.fulfill({
          status: 202,
          json: {
            assessment_id: `ass-${body.submission_id}`,
            job_id: `job-${body.submission_id}`,
          },
        });
      }
      if (url.pathname.startsWith('/api/v1/jobs/job-')) {
        const subId = url.pathname.replace('/api/v1/jobs/job-', '');
        return route.fulfill({
          status: 200,
          json: {
            job_id: `job-${subId}`,
            assessment_id: `ass-${subId}`,
            state: 'deferred',
            reason_code: 'missing_credentials',
          },
        });
      }
      return route.fulfill({ status: 404, json: {} });
    });

    await context.addInitScript(() => {
      const original = File.prototype.arrayBuffer;
      const held = new Map<
        string,
        { resolve: () => void; reject: (msg: string) => void }
      >();
      (
        window as unknown as {
          __fe0601HeldFiles: typeof held;
        }
      ).__fe0601HeldFiles = held;

      File.prototype.arrayBuffer = function () {
        if (!this.name.startsWith('held-')) {
          return original.call(this);
        }
        const file = this;
        return new Promise((res, rej) => {
          held.set(file.name, {
            resolve: () => {
              held.delete(file.name);
              original.call(file).then(res, rej);
            },
            reject: (msg: string) => {
              held.delete(file.name);
              rej(new DOMException(msg, 'NotReadableError'));
            },
          });
        });
      };
    });

    const page = await context.newPage();
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/writing/task2');
    await expect(page.getByTestId('active-session-card')).toBeVisible();

    const editor = page.getByTestId('essay-editor-textarea');
    const fileInput = page.getByTestId('load-raw-txt-input');
    const submitBtn = page.getByTestId('submit-essay-button');
    const clearBtn = page.getByTestId('clear-draft-button');

    await expect(editor).toBeEnabled();
    await expect(submitBtn).toBeEnabled();

    // 1. Seed Draft A, attach held .txt, verify honest UI reading lock + status, trigger form submit, then pointer Clear Draft -> 0 POSTs!
    const draftA =
      'synthetic_input; not an accuracy measurement\r\nDraft A before Clear Draft cancellation.';
    await editor.fill(draftA);

    await fileInput.setInputFiles({
      name: 'held-cancel-1.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(
        'synthetic_input; not an accuracy measurement\r\nHeld replacement 1.',
        'utf8',
      ),
    });
    await page.waitForFunction(() =>
      (
        window as unknown as { __fe0601HeldFiles: Map<string, unknown> }
      ).__fe0601HeldFiles.has('held-cancel-1.txt'),
    );

    await expect(submitBtn).toBeDisabled();
    await expect(page.getByTestId('raw-file-reading-status')).toContainText(
      /Đang đọc tệp \.txt|Reading \.txt file/,
    );

    // Exercise handler directly via programmatic form submit event while file read is held
    await page.evaluate(() => {
      const btn = document.querySelector('[data-testid="submit-essay-button"]');
      btn
        ?.closest('form')
        ?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });

    // Clear Draft before releasing held file read
    await clearBtn.click();
    await expect(editor).toHaveValue('');

    // Release held file read and settle render frames
    await page.evaluate(() => {
      (
        window as unknown as {
          __fe0601HeldFiles: Map<string, { resolve: () => void }>;
        }
      ).__fe0601HeldFiles
        .get('held-cancel-1.txt')
        ?.resolve();
    });
    await page.evaluate(
      () =>
        new Promise((r) =>
          requestAnimationFrame(() => requestAnimationFrame(r)),
        ),
    );

    expect(capturedSubmissions).toHaveLength(0);
    expect(capturedAssessments).toHaveLength(0);
    await expect(editor).toHaveValue('');

    // Reload: draft remains empty and 0 background POSTs occur
    await page.reload();
    await expect(editor).toBeEnabled();
    await expect(editor).toHaveValue('');
    expect(capturedSubmissions).toHaveLength(0);

    // 2. Keyboard Clear Draft path: seed Draft A2, attach held .txt, trigger form submit, focus Clear Draft & press Enter -> 0 POSTs!
    await editor.fill(draftA + ' Second pass.');
    await fileInput.setInputFiles({
      name: 'held-cancel-kbd.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(
        'synthetic_input; not an accuracy measurement\r\nHeld keyboard cancel.',
        'utf8',
      ),
    });
    await page.waitForFunction(() =>
      (
        window as unknown as { __fe0601HeldFiles: Map<string, unknown> }
      ).__fe0601HeldFiles.has('held-cancel-kbd.txt'),
    );
    await page.evaluate(() => {
      document
        .querySelector('[data-testid="submit-essay-button"]')
        ?.closest('form')
        ?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });
    await clearBtn.focus();
    await page.keyboard.press('Enter');
    await expect(editor).toHaveValue('');

    await page.evaluate(() => {
      (
        window as unknown as {
          __fe0601HeldFiles: Map<string, { resolve: () => void }>;
        }
      ).__fe0601HeldFiles
        .get('held-cancel-kbd.txt')
        ?.resolve();
    });
    await page.evaluate(
      () =>
        new Promise((r) =>
          requestAnimationFrame(() => requestAnimationFrame(r)),
        ),
    );
    expect(capturedSubmissions).toHaveLength(0);

    // 3. .txt read failure (file.arrayBuffer() throws): preserves existing Draft A3 intact, surfaces localized alert, and dispatches 0 POSTs!
    const draftA3 =
      'synthetic_input; not an accuracy measurement. Existing draft preserved on read error.';
    await editor.fill(draftA3);
    await fileInput.setInputFiles({
      name: 'held-fail-read.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from('unreadable', 'utf8'),
    });
    await page.waitForFunction(() =>
      (
        window as unknown as { __fe0601HeldFiles: Map<string, unknown> }
      ).__fe0601HeldFiles.has('held-fail-read.txt'),
    );
    await page.evaluate(() => {
      document
        .querySelector('[data-testid="submit-essay-button"]')
        ?.closest('form')
        ?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });
    await page.evaluate(() => {
      (
        window as unknown as {
          __fe0601HeldFiles: Map<string, { reject: (m: string) => void }>;
        }
      ).__fe0601HeldFiles
        .get('held-fail-read.txt')
        ?.reject('Simulated unreadable file');
    });

    await expect(page.getByTestId('raw-file-read-error')).toBeVisible();
    await expect(fileInput).toHaveAttribute('aria-invalid', 'true');
    await expect(editor).toHaveValue(draftA3);
    expect(capturedSubmissions).toHaveLength(0);

    // 4. Positive control A: valid .txt upload (not cleared) submits exact CRLF + NFD + emoji once
    await clearBtn.click();
    await expect(editor).toHaveValue('');
    const validUploadedTxt =
      'synthetic_input; not an accuracy measurement\r\n' +
      'Vie\u0323\u0302t Nam 🌍 valid .txt upload submitted without Clear Draft.';
    await fileInput.setInputFiles({
      name: 'valid-upload.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(validUploadedTxt, 'utf8'),
    });
    await expect(editor).toHaveValue(/submitted without Clear Draft\./);
    await expect(submitBtn).toBeEnabled();
    await submitBtn.click();
    await expect(page.getByTestId('job-state-label')).toContainText('deferred');
    expect(capturedSubmissions).toHaveLength(1);
    expect(capturedSubmissions[0]!.answer).toBe(validUploadedTxt);

    // 5. Positive control B: Clear Draft -> valid new Draft B submits once with fresh payload & rotated Idempotency-Key
    await clearBtn.click();
    await expect(editor).toHaveValue('');
    const draftB =
      'synthetic_input; not an accuracy measurement. Fresh Draft B after Clear Draft.';
    await editor.fill(draftB);
    await submitBtn.click();
    await expect.poll(() => capturedSubmissions.length).toBe(2);
    expect(capturedSubmissions[1]!.answer).toBe(draftB);
    expect(capturedSubmissions[1]!.idempKey).not.toBe(
      capturedSubmissions[0]!.idempKey,
    );
  });

  test('FE-06-02 (P2): locks desk inputs with accessible bilingual status during /api/v1/auth/me hydration, delivers post-hydration .txt to exact user with zero guest leak, isolates account/epoch switches, and degrades safely on offline auth', async ({
    context,
  }) => {
    const userB = {
      user_id: '01939b10-4a00-7000-8000-000000000072',
      email: 'learner2@example.invalid',
      display_name: 'Learner Two',
      locale: 'en' as const,
    };

    let activeAuthMode: 'userA' | 'userB' | 'offline_503' = 'userA';
    let loginSeq = 0;
    let holdAuthMe = false;
    let releaseAuthMe: (() => void) | null = null;
    let notifyAuthMeHeld: (() => void) | null = null;

    const armAuthMeHold = () => {
      holdAuthMe = true;
      return new Promise<void>((res) => {
        notifyAuthMeHeld = res;
      });
    };

    await context.route('**/api/v1/**', async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname === '/api/v1/capabilities') {
        return route.fulfill({
          status: 200,
          json: {
            contract_version: 'sw-api-v1',
            features: [
              {
                id: 'writing.task2.scoring',
                skill: 'writing',
                task: 'task2',
                status: 'ready',
                reason: 'Stub ready',
                modes: ['daily', 'advanced'],
              },
            ],
            providers: [],
          },
        });
      }
      if (url.pathname === '/api/v1/auth/me') {
        if (holdAuthMe) {
          notifyAuthMeHeld?.();
          notifyAuthMeHeld = null;
          await new Promise<void>((res) => {
            releaseAuthMe = () => {
              holdAuthMe = false;
              res();
            };
          });
        }
        if (activeAuthMode === 'offline_503') {
          return route.fulfill({
            status: 503,
            json: {
              error: {
                code: 'service_unavailable',
                message: 'Auth service unreachable',
                retryable: true,
                request_id: 'r_auth_503',
              },
            },
          });
        }
        const user = activeAuthMode === 'userA' ? TEST_USER_A : userB;
        return route.fulfill({
          status: 200,
          json: {
            user,
            csrf_token: `csrf_${activeAuthMode}_${loginSeq}`,
            expires_at: '2099-12-31T23:59:59Z',
          },
        });
      }
      if (url.pathname === '/api/v1/auth/csrf') {
        return route.fulfill({
          status: 200,
          json: { csrf_token: `csrf_${activeAuthMode}_${loginSeq}` },
        });
      }
      if (url.pathname === '/api/v1/auth/logout') {
        return route.fulfill({ status: 200, json: { status: 'logged_out' } });
      }
      if (url.pathname === '/api/v1/auth/login') {
        loginSeq += 1;
        const user = activeAuthMode === 'userA' ? TEST_USER_A : userB;
        return route.fulfill({
          status: 200,
          json: {
            user,
            csrf_token: `csrf_login_${loginSeq}`,
            expires_at: '2099-12-31T23:59:59Z',
          },
        });
      }
      return route.fulfill({ status: 404, json: {} });
    });

    await context.addInitScript(() => {
      const original = File.prototype.arrayBuffer;
      const held = new Map<string, () => void>();
      (
        window as unknown as { __fe0602HeldReads: Map<string, () => void> }
      ).__fe0602HeldReads = held;
      File.prototype.arrayBuffer = function () {
        if (!this.name.startsWith('held-')) {
          return original.call(this);
        }
        const file = this;
        return new Promise((res, rej) => {
          held.set(file.name, () => {
            held.delete(file.name);
            original.call(file).then(res, rej);
          });
        });
      };
    });

    const page = await context.newPage();
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/writing/task2');
    await expect(page.getByTestId('active-session-card')).toContainText(
      TEST_USER_A.display_name,
    );

    const editor = page.getByTestId('essay-editor-textarea');
    const fileInput = page.getByTestId('load-raw-txt-input');

    // 1. Reload with delayed /api/v1/auth/me (Vietnamese locale) -> verify disabled controls, visible status banner, & aria-describedby linkage
    const authHeldVi = armAuthMeHold();
    await page.reload({ waitUntil: 'domcontentloaded' });
    await authHeldVi;

    const hydrationNotice = page.getByTestId('session-hydration-notice');
    await expect(hydrationNotice).toBeVisible();
    await expect(hydrationNotice).toContainText('Đang khôi phục phiên làm việc');
    await expect(fileInput).toBeDisabled();
    await expect(editor).toBeDisabled();
    await expect(page.getByTestId('prompt-select')).toBeDisabled();
    await expect(page.getByTestId('prompt-textarea')).toBeDisabled();
    await expect(page.getByTestId('clear-draft-button')).toBeDisabled();
    await expect(page.getByTestId('submit-essay-button')).toBeDisabled();
    await expect(page.getByTestId('cloud-consent-checkbox')).toBeDisabled();

    const describedLinkage = await page.evaluate(() => {
      const noticeId = document.querySelector(
        '[data-testid="session-hydration-notice"]',
      )?.id;
      const inputDesc =
        document
          .querySelector('[data-testid="load-raw-txt-input"]')
          ?.getAttribute('aria-describedby') ?? '';
      const editorDesc =
        document
          .querySelector('[data-testid="essay-editor-textarea"]')
          ?.getAttribute('aria-describedby') ?? '';
      return {
        hasNoticeId: Boolean(noticeId),
        linkedToInput: Boolean(
          noticeId && inputDesc.split(/\s+/).includes(noticeId),
        ),
        linkedToEditor: Boolean(
          noticeId && editorDesc.split(/\s+/).includes(noticeId),
        ),
      };
    });
    expect(describedLinkage).toEqual({
      hasNoticeId: true,
      linkedToInput: true,
      linkedToEditor: true,
    });

    // Switch UI locale to English while still hydrating -> verify bilingual "Restoring session" message, and verify handler guard blocks forced change
    await page.getByTestId('locale-select').selectOption('en');
    await expect(hydrationNotice).toContainText('Restoring session');

    await page.evaluate(() => {
      const inp = document.querySelector(
        '[data-testid="load-raw-txt-input"]',
      ) as HTMLInputElement | null;
      if (inp) {
        const dt = new DataTransfer();
        dt.items.add(
          new File(
            ['synthetic_input; not an accuracy measurement\r\nPremature'],
            'premature.txt',
            { type: 'text/plain' },
          ),
        );
        inp.files = dt.files;
        inp.dispatchEvent(new Event('change', { bubbles: true }));
      }
    });

    // Settle /api/v1/auth/me -> notice disappears, inputs enable, zero premature text migrated
    (releaseAuthMe as (() => void) | null)?.();
    await expect(hydrationNotice).toHaveCount(0);
    await expect(fileInput).toBeEnabled();
    await expect(editor).toBeEnabled();
    await expect(editor).toHaveValue('');

    // 2. Post-hydration valid .txt upload -> exact CRLF + NFD + emoji persisted to TEST_USER_A with zero guest pollution
    const uploadedTxt =
      'synthetic_input; not an accuracy measurement\r\n' +
      'Vie\u0323\u0302t Nam 🌍 authenticated post-hydration upload.\r\n' +
      'Third line CRLF.';
    await fileInput.setInputFiles({
      name: 'post-hydration.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(uploadedTxt, 'utf8'),
    });
    await expect(editor).toHaveValue(/Third line CRLF\./);

    const storageAfterUpload = await page.evaluate((uidA) => {
      const userRaw = localStorage.getItem(
        `ielts_ai_lab:v1:draft:${encodeURIComponent(uidA)}:writing:task2:wt2-urban-transit-01`,
      );
      const guestRaw = localStorage.getItem(
        'ielts_ai_lab:v1:draft:guest_device_only:writing:task2:wt2-urban-transit-01',
      );
      const legacyGuestRaw = localStorage.getItem(
        'ielts_ai_lab:v1:draft:__guest__:writing:task2:wt2-urban-transit-01',
      );
      return {
        userAnswer: userRaw
          ? (JSON.parse(userRaw) as { answerText: string }).answerText
          : null,
        guestRaw,
        legacyGuestRaw,
      };
    }, TEST_USER_A.user_id);
    expect(storageAfterUpload.userAnswer).toBe(uploadedTxt);
    expect(storageAfterUpload.guestRaw).toBeNull();
    expect(storageAfterUpload.legacyGuestRaw).toBeNull();

    await page.reload();
    await expect(editor).toBeEnabled();
    await expect(editor).toHaveValue(uploadedTxt.replace(/\r\n/g, '\n'));

    // 3. Same-user_id new-epoch re-login mid-read isolation: hold file read in User B epoch 1 -> logout -> re-login same User B (epoch 2) -> release stale read -> 0 leak!
    await page.getByTestId('logout-button').click();
    await expect(page.getByTestId('guest-session-card')).toBeVisible();
    activeAuthMode = 'userB';
    await page.locator('nav:visible a[href="/"]').first().click();
    await page.getByTestId('login-email-input').fill(userB.email);
    await page.getByTestId('login-password-input').fill('Password-UserB-123!');
    await page.getByTestId('login-submit-button').click();
    await expect(page.getByTestId('active-session-card')).toContainText(
      userB.display_name,
    );

    await page.locator('nav:visible a[href="/writing/task2"]').first().click();
    await expect(fileInput).toBeEnabled();
    await fileInput.setInputFiles({
      name: 'held-same-user-old-epoch.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from(
        'synthetic_input; not an accuracy measurement\r\nStale epoch 1 file.',
        'utf8',
      ),
    });
    await page.waitForFunction(() =>
      (
        window as unknown as { __fe0602HeldReads: Map<string, unknown> }
      ).__fe0602HeldReads.has('held-same-user-old-epoch.txt'),
    );

    // Logout User B (epoch 1) and re-login as the EXACT SAME User B (epoch 2)
    await page.getByTestId('logout-button').click();
    await expect(page.getByTestId('guest-session-card')).toBeVisible();
    await page.locator('nav:visible a[href="/"]').first().click();
    await page.getByTestId('login-email-input').fill(userB.email);
    await page.getByTestId('login-password-input').fill('Password-UserB-123!');
    await page.getByTestId('login-submit-button').click();
    await expect(page.getByTestId('active-session-card')).toContainText(
      userB.display_name,
    );

    await page.locator('nav:visible a[href="/writing/task2"]').first().click();
    await expect(editor).toBeEnabled();
    await expect(editor).toHaveValue('');

    // Release epoch-1 held file read -> epoch-2 User B editor and storage MUST remain empty!
    await page.evaluate(() => {
      (
        window as unknown as { __fe0602HeldReads: Map<string, () => void> }
      ).__fe0602HeldReads
        .get('held-same-user-old-epoch.txt')
        ?.();
    });
    await page.evaluate(
      () =>
        new Promise((r) =>
          requestAnimationFrame(() => requestAnimationFrame(r)),
        ),
    );
    await expect(editor).toHaveValue('');

    // 4. /api/v1/auth/me failure (503) fallback -> unlocks cleanly into fail-closed guest local practice without hanging
    activeAuthMode = 'offline_503';
    await page.reload();
    await expect(hydrationNotice).toHaveCount(0);
    await expect(editor).toBeEnabled();
    await expect(fileInput).toBeEnabled();
    await expect(page.getByTestId('cloud-consent-checkbox')).not.toBeChecked();
  });
});
