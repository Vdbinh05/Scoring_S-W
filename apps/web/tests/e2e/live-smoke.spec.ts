import { expect, test } from '@playwright/test';

test.describe('F3 Scenario (10): Live Backend Unreachable, Invalid JSON, 401, and 429 Idempotent Retry', () => {
  test('shows honest unavailable banner without fixture fallback and announces localized Vietnamese error when live API is down', async ({
    page,
  }) => {
    await page.goto('/writing/task2');

    // Live mode MUST show honest unavailable banner and NEVER show dev fixture banner
    await expect(page.getByTestId('live-api-unavailable-banner')).toBeVisible();
    await expect(page.getByTestId('fixture-mode-banner')).toHaveCount(0);

    // FE-QA-006: Submitting while live API is down announces localized Vietnamese error, never raw "Failed to fetch"
    await page
      .getByTestId('essay-editor-textarea')
      .fill('Testing localized live network error announcement.');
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
    await expect(page.getByTestId('submission-error-banner')).not.toContainText(
      'Failed to fetch',
    );
  });

  test('FE-QA-003: disables Mock mode and blocks Mock submission when live /api/v1/capabilities reports status experimental', async ({
    page,
  }) => {
    await page.route('**/api/v1/capabilities', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          contract_version: 'sw-api-v1',
          features: [
            {
              id: 'writing_task2',
              skill: 'writing',
              task: 'task2',
              status: 'experimental',
              reason: 'Rubric calibration in progress; Mock disabled.',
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
          user: {
            user_id: '01939b10-4a00-7000-8000-000000000078',
            email: 'live.exp@example.invalid',
            display_name: 'Live Experimental Gate Learner',
            locale: 'vi',
          },
          csrf_token: 'csrf_live_exp_token_1234567890',
          expires_at: '2026-12-31T23:59:59Z',
        }),
      });
    });

    await page.goto('/writing/task2?mode=mock');

    await expect(
      page.getByTestId('mock-capability-blocked-alert'),
    ).toContainText('Rubric calibration in progress; Mock disabled.');
    await expect(page.getByTestId('mode-radio-mock')).toBeDisabled();
    await expect(page.getByTestId('submit-essay-button')).toBeDisabled();
  });

  test('preserves local draft on invalid JSON, 401, and 429 Retry-After, reusing identical Idempotency-Key across retries and omitting unavailable cloud provider_id (FE-QA-011)', async ({
    page,
  }) => {
    const observedIdempKeys: string[] = [];
    const observedPayloads: Record<string, unknown>[] = [];
    let attempt = 0;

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
              status: 'ready',
              reason: 'Live route test',
              modes: ['daily', 'advanced', 'mock'],
            },
          ],
          providers: [
            {
              provider_id: 'gemini',
              modality: 'text',
              status: 'unavailable',
              reason: 'GEMINI_API_KEY unset on live BE',
              requires_cloud_consent: true,
              supports_byok: true,
            },
            {
              provider_id: 'deterministic-synthetic-stub',
              modality: 'text',
              status: 'experimental',
              reason: 'Server fallback examiner active',
              requires_cloud_consent: false,
              supports_byok: false,
            },
          ],
        }),
      });
    });

    await page.route('**/api/v1/auth/me', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          user: {
            user_id: '01939b10-4a00-7000-8000-000000000077',
            email: 'live.test@example.invalid',
            display_name: 'Live Smoke Learner',
            locale: 'vi',
          },
          csrf_token: 'csrf_live_smoke_token_1234567890',
          expires_at: '2026-12-31T23:59:59Z',
        }),
      });
    });

    await page.route('**/api/v1/auth/csrf', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ csrf_token: 'csrf_live_smoke_token_1234567890' }),
      });
    });

    await page.route('**/api/v1/submissions', async (route) => {
      attempt += 1;
      const key = route.request().headers()['idempotency-key'] ?? '';
      observedIdempKeys.push(key);
      observedPayloads.push(
        route.request().postDataJSON() as Record<string, unknown>,
      );

      if (attempt === 1) {
        // Malformed HTML proxy error (invalid JSON)
        await route.fulfill({
          status: 502,
          contentType: 'text/html',
          body: '<html><body>502 Bad Gateway</body></html>',
        });
        return;
      }
      if (attempt === 2) {
        // HTTP 429 Rate Limited with Retry-After exposed over CORS
        await route.fulfill({
          status: 429,
          headers: {
            'Retry-After': '25',
            'Access-Control-Expose-Headers': 'Retry-After, X-Request-Id',
          },
          contentType: 'application/json',
          body: JSON.stringify({
            error: {
              code: 'rate_limited',
              message: 'Quota temporarily throttled',
              retryable: true,
              request_id: 'req_live_429',
            },
          }),
        });
        return;
      }
      // HTTP 401 Session Expired
      await route.fulfill({
        status: 401,
        contentType: 'application/json',
        body: JSON.stringify({
          error: {
            code: 'unauthenticated',
            message: 'Session expired',
            retryable: false,
            request_id: 'req_live_401',
          },
        }),
      });
    });

    await page.goto('/writing/task2');
    const essayText =
      'Resilient live essay body that must survive 502 invalid JSON, 429, and 401 without data loss.';
    await page.getByTestId('essay-editor-textarea').fill(essayText);

    // Attempt 1: 502 invalid JSON
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('submission-error-banner')).toContainText(
      'invalid_json',
    );
    await expect(page.getByTestId('draft-save-status')).toContainText(
      'Chưa đồng bộ',
    );
    await expect(page.getByTestId('essay-editor-textarea')).toHaveValue(
      essayText,
    );

    // Attempt 2: 429 Retry-After 25s -> MUST reuse identical Idempotency-Key!
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('submission-error-banner')).toContainText(
      '25s',
    );
    await expect(page.getByTestId('essay-editor-textarea')).toHaveValue(
      essayText,
    );

    // Attempt 3: 401 -> MUST still preserve draft and reuse identical Idempotency-Key!
    await page.getByTestId('submit-essay-button').click();
    await expect(page.getByTestId('submission-error-banner')).toContainText(
      'unauthenticated',
    );
    await expect(page.getByTestId('essay-editor-textarea')).toHaveValue(
      essayText,
    );

    expect(observedIdempKeys).toHaveLength(3);
    expect(observedIdempKeys[0]).toMatch(/^sub-/);
    expect(observedIdempKeys[1]).toBe(observedIdempKeys[0]);
    expect(observedIdempKeys[2]).toBe(observedIdempKeys[0]);
    expect('provider_id' in (observedPayloads[0] ?? {})).toBe(false);
  });
});
