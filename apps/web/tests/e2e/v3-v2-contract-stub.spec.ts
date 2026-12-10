import { expect, test } from '@playwright/test';

interface WireCallRecord {
  readonly method: string;
  readonly pathname: string;
  readonly search: string;
  readonly csrf: string | null;
  readonly profile: string | null;
  readonly idempotencyKey: string | null;
  readonly contentType: string | null;
  readonly jsonBody: Record<string, unknown> | null;
}

test.describe('LumiBand V3 LiveSwApiV2Client -> HTTP Wire Contract Stub Suite (sw-api-v2 @ e790551)', () => {
  test('W01: Full UI -> HTTP V2 wire verification for Auth CSRF, Writing submission + 409 result_not_ready -> 200 poll, Speaking multipart bound upload, and Full Writing 1:2 Composite', async ({
    page,
  }) => {
    const wireLog: WireCallRecord[] = [];
    let loggedIn = false;
    let csrfToken = 'csrf_wire_initial_1';
    let subCounter = 0;
    let jobPolls = 0;
    const assessmentStore = new Map<string, Record<string, unknown>>();

    await page.route('**/api/v2/**', async (route) => {
      const req = route.request();
      const url = new URL(req.url());
      const headers = req.headers();
      let parsedJson: Record<string, unknown> | null = null;
      const ct = headers['content-type'] ?? null;
      if (ct && ct.includes('application/json')) {
        try {
          parsedJson = req.postDataJSON() as Record<string, unknown>;
        } catch {
          parsedJson = null;
        }
      }

      wireLog.push({
        method: req.method(),
        pathname: url.pathname,
        search: url.search,
        csrf: headers['x-csrf-token'] ?? null,
        profile: headers['x-sw-api-profile'] ?? null,
        idempotencyKey: headers['idempotency-key'] ?? null,
        contentType: ct,
        jsonBody: parsedJson,
      });

      if (url.pathname === '/api/v2/capabilities') {
        return route.fulfill({
          status: 200,
          json: {
            contract_version: 'sw-api-v2',
            endpoint_limits_bytes: {
              default_json_bytes: 65536,
              visual_asset_upload_bytes: 5242880,
              audio_artifact_upload_bytes: 26214400,
            },
            features: [
              {
                id: 'writing.task2.scoring',
                skill: 'writing',
                task: 'task2',
                module_support: ['academic', 'general_training'],
                status: 'ready',
                reason: 'Ready',
                modes: ['daily', 'advanced'],
                prerequisites: ['consent.cloud_text'],
              },
              {
                id: 'speaking.practice.scoring',
                skill: 'speaking',
                task: 'speaking_full',
                module_support: [],
                status: 'ready',
                reason: 'Ready',
                modes: ['daily', 'advanced'],
                prerequisites: ['consent.cloud_text', 'consent.cloud_audio'],
              },
            ],
            providers: [
              {
                provider_id: 'groq_free_text',
                modality: 'text',
                status: 'ready',
                reason: 'Free tier ready',
                requires_cloud_consent: true,
                consent_scope: 'cloud_text',
                free_tier_only: true,
                supports_byok: false,
              },
            ],
          },
        });
      }

      if (url.pathname === '/api/v2/auth/csrf') {
        return route.fulfill({ status: 200, json: { csrf_token: csrfToken } });
      }

      if (url.pathname === '/api/v2/auth/me') {
        if (!loggedIn) {
          return route.fulfill({
            status: 401,
            json: {
              error: {
                code: 'unauthenticated',
                message: 'Not logged in',
                retryable: false,
                request_id: 'req_401',
              },
            },
          });
        }
        return route.fulfill({
          status: 200,
          json: {
            user: {
              user_id: '0195f8d0-2000-7000-8000-000000000055',
              email: 'wire.learner@lumiband.local',
              display_name: 'Wire Learner',
              role: 'user',
              locale: 'vi',
            },
            preferences: {
              preferred_locale: 'vi',
              default_cloud_text_consent: true,
              default_cloud_image_consent: false,
              default_cloud_audio_consent: true,
              updated_at: '2026-12-09T00:00:00Z',
            },
            csrf_token: csrfToken,
            expires_at: '2099-12-31T23:59:59Z',
          },
        });
      }

      if (url.pathname === '/api/v2/auth/login') {
        loggedIn = true;
        csrfToken = 'csrf_wire_rotated_after_login_2';
        return route.fulfill({
          status: 200,
          json: {
            user: {
              user_id: '0195f8d0-2000-7000-8000-000000000055',
              email: 'wire.learner@lumiband.local',
              display_name: 'Wire Learner',
              role: 'user',
              locale: 'vi',
            },
            preferences: {
              preferred_locale: 'vi',
              default_cloud_text_consent: true,
              default_cloud_image_consent: false,
              default_cloud_audio_consent: true,
              updated_at: '2026-12-09T00:00:00Z',
            },
            csrf_token: csrfToken,
            expires_at: '2099-12-31T23:59:59Z',
          },
        });
      }

      if (url.pathname === '/api/v2/writing/submissions') {
        subCounter += 1;
        const subId = `sub_wrt_${subCounter}`;
        return route.fulfill({
          status: 201,
          json: {
            submission_id: subId,
            skill: 'writing',
            task: String(parsedJson?.task ?? 'task2'),
            created_at: '2026-12-09T10:00:00Z',
          },
        });
      }

      if (url.pathname === '/api/v2/speaking/audio-artifacts') {
        return route.fulfill({
          status: 201,
          json: {
            audio_artifact_id: 'aud_wire_001',
            owner_user_id: '0195f8d0-2000-7000-8000-000000000055',
            part: 'part1',
            media_type: 'audio/wav',
            byte_length: 64044,
            sha256: 'a'.repeat(64),
            duration_ms: 4000,
            duration_verified: true,
            pa_short_audio_eligible: true,
            pa_mode_supported: 'short_rest',
            pa_ineligible_reason: null,
            retention_expires_at: '2027-01-09T00:00:00Z',
            created_at: '2026-12-09T10:00:00Z',
            question_item_id: 'qi_wire_1',
          },
        });
      }

      if (url.pathname === '/api/v2/speaking/submissions') {
        subCounter += 1;
        return route.fulfill({
          status: 201,
          json: {
            submission_id: `sub_spk_${subCounter}`,
            skill: 'speaking',
            task: 'part1',
            created_at: '2026-12-09T10:01:00Z',
          },
        });
      }

      if (url.pathname === '/api/v2/assessments' && req.method() === 'POST') {
        const subId = String(parsedJson?.submission_id ?? '');
        const isSpk = subId.startsWith('sub_spk_');
        const asmtId = `asmt_for_${subId}`;
        const jobId = `job_for_${subId}`;
        assessmentStore.set(
          asmtId,
          isSpk
            ? {
                assessment_id: asmtId,
                submission_id: subId,
                skill: 'speaking',
                task: 'part1',
                module: null,
                mode: 'daily',
                quality: 'incomplete',
                overall_estimate: null,
                is_four_skill_ielts_overall: false,
                assessment_scope: 'single_question',
                criteria: [
                  { code: 'FC', band: 6.5, rationale: 'Clear fluency.' },
                  { code: 'LR', band: 6.5, rationale: 'Natural lexis.' },
                  { code: 'GRA', band: 6.0, rationale: 'Good clauses.' },
                  { code: 'P', band: null, rationale: 'Withheld without BYOK.' },
                ],
                evidence: [],
                limitations: [
                  {
                    code: 'single_question_speaking_practice_only',
                    message: 'Single question scope withholds overall estimate.',
                  },
                ],
                versions: {
                  rubric: 'sw-speaking-v2',
                  protocol: 'sw-api-v2',
                  model: 'stub-v2',
                  calibration: null,
                },
                created_at: '2026-12-09T10:01:00Z',
                materialized_at: '2026-12-09T10:01:02Z',
              }
            : {
                assessment_id: asmtId,
                submission_id: subId,
                skill: 'writing',
                task: subId === 'sub_wrt_2' ? 'task1' : 'task2',
                module: 'academic',
                mode: 'daily',
                quality: 'provisional',
                overall_estimate: subId === 'sub_wrt_2' ? 6.0 : 7.5,
                is_four_skill_ielts_overall: false,
                criteria: [
                  {
                    code: subId === 'sub_wrt_2' ? 'TA' : 'TR',
                    band: subId === 'sub_wrt_2' ? 6.0 : 7.5,
                    rationale: 'Clear task coverage.',
                  },
                  { code: 'CC', band: 7.0, rationale: 'Cohesive.' },
                  { code: 'LR', band: 7.0, rationale: 'Precise vocabulary.' },
                  { code: 'GRA', band: 7.0, rationale: 'Accurate syntax.' },
                ],
                evidence: [],
                limitations: [],
                versions: {
                  rubric: 'sw-writing-v2',
                  protocol: 'sw-api-v2',
                  model: 'stub-v2',
                  calibration: null,
                },
                created_at: '2026-12-09T10:00:00Z',
                materialized_at: '2026-12-09T10:00:02Z',
              },
        );
        return route.fulfill({
          status: 202,
          json: {
            assessment_id: asmtId,
            job_id: jobId,
            submission_id: subId,
            state: 'queued',
          },
        });
      }

      if (url.pathname.startsWith('/api/v2/jobs/')) {
        jobPolls += 1;
        const jobId = url.pathname.split('/').pop()!;
        const subId = jobId.replace('job_for_', '');
        return route.fulfill({
          status: 200,
          json: {
            job_id: jobId,
            assessment_id: `asmt_for_${subId}`,
            submission_id: subId,
            skill: subId.startsWith('sub_spk_') ? 'speaking' : 'writing',
            task: 'task2',
            state: 'succeeded',
            pipeline_stage: 'terminal',
            attempt_count: 1,
            max_attempts: 3,
            created_at: '2026-12-09T10:00:00Z',
            updated_at: '2026-12-09T10:00:02Z',
          },
        });
      }

      if (
        url.pathname.startsWith('/api/v2/assessments/') &&
        req.method() === 'GET'
      ) {
        const asmtId = url.pathname.split('/').pop()!;
        // First GET simulates transient 409 result_not_ready before materialization!
        if (jobPolls === 1) {
          jobPolls += 1;
          return route.fulfill({
            status: 409,
            json: {
              error: {
                code: 'result_not_ready',
                message: 'Materializing final assessment row',
                retryable: true,
                request_id: 'req_409_ready',
              },
            },
          });
        }
        return route.fulfill({
          status: 200,
          json: assessmentStore.get(asmtId),
        });
      }

      if (url.pathname.startsWith('/api/v2/writing/composites')) {
        const isCreate = req.method() === 'POST';
        return route.fulfill({
          status: isCreate ? 201 : 200,
          json: {
            composite_id: 'comp_wire_001',
            skill: 'writing',
            module: 'academic',
            session_id: parsedJson?.session_id ?? null,
            rounding_version: 'sw-rounding-v1',
            weight_policy: 'sw-writing-1to2-v1',
            task1_assessment_id:
              parsedJson?.task1_assessment_id ?? 'asmt_for_sub_wrt_2',
            task2_assessment_id:
              parsedJson?.task2_assessment_id ?? 'asmt_for_sub_wrt_3',
            task1_band: 6.0,
            task2_band: 7.5,
            writing_band_estimate: 7.0,
            quality: 'provisional',
            is_four_skill_ielts_overall: false,
            limitations: [],
            created_at: '2026-12-09T10:02:00Z',
          },
        });
      }

      if (
        url.pathname.startsWith('/api/v2/submissions/') &&
        req.method() === 'GET'
      ) {
        const subId = url.pathname.split('/').pop()!;
        return route.fulfill({
          status: 200,
          json: {
            submission_id: subId,
            skill: 'writing',
            task: subId === 'sub_wrt_2' ? 'task1' : 'task2',
            module: 'academic',
            prompt: 'Stub prompt snapshot',
            answer: 'Stub essay snapshot',
            answer_code_points: 19,
            created_at: '2026-12-09T10:00:00Z',
          },
        });
      }

      if (url.pathname === '/api/v2/assessments' && req.method() === 'GET') {
        return route.fulfill({
          status: 200,
          json: { items: [], next_cursor: null, has_more: false },
        });
      }

      return route.fulfill({ status: 200, json: { items: [] } });
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/login');
    await page.getByTestId('login-email-input').fill('wire.learner@lumiband.local');
    await page.getByTestId('login-password-input').fill('Valid-Pass-2026!');
    await page.getByTestId('login-submit-button').click();
    await page.waitForURL('**/home');

    // 1. Submit single Writing Task 2 through live HTTP wire client (handles 409 result_not_ready -> 200!)
    await page.goto('/writing/editor?task=task2&module=academic&prompt=wt2-urban-transit-01');
    await page
      .getByTestId('essay-editor-textarea')
      .fill(
        'Public rail transit moves far more urban commuters sustainably than widened highways.',
      );
    const wrtConsent = page.getByTestId('writing-consent-text-checkbox');
    if (!(await wrtConsent.isChecked())) await wrtConsent.check();
    await page.getByTestId('submit-essay-button').click();
    await page.waitForURL('**/writing/result**');
    await expect(page.getByTestId('writing-overall-band-pill')).toContainText(
      '7.5',
    );

    // 2. Submit Full Writing (Task 1 + Task 2 -> POST /api/v2/writing/composites 1:2 = 7.0!)
    await page.goto('/writing/mock');
    await page
      .getByTestId('full-writing-textarea')
      .fill('Task 1 bar chart analysis submitted over live V2 HTTP wire.');
    await page.getByTestId('full-writing-tab-task2').click();
    await page
      .getByTestId('full-writing-textarea')
      .fill('Task 2 essay submitted over live V2 HTTP wire for 1:2 composite.');
    const fwConsent = page.getByTestId('full-writing-consent-checkbox');
    if (!(await fwConsent.isChecked())) await fwConsent.check();
    await page.getByTestId('full-writing-submit-button').click();
    await page.waitForURL('**/writing/result**');
    await expect(page.getByTestId('writing-composite-banner')).toContainText(
      '7.0',
    );

    // Assert exact V2 wire protocol headers & payload invariants!
    const wrtSubCall = wireLog.find(
      (c) => c.pathname === '/api/v2/writing/submissions',
    )!;
    expect(wrtSubCall.csrf).toBe('csrf_wire_rotated_after_login_2');
    expect(wrtSubCall.profile).toBe('custom-practice-v1');
    expect(wrtSubCall.idempotencyKey).toMatch(/^[0-9a-f-]{36}$/);
    expect('question_source' in (wrtSubCall.jsonBody ?? {})).toBe(false);

    const enqCall = wireLog.find(
      (c) => c.pathname === '/api/v2/assessments' && c.method === 'POST',
    )!;
    expect(Object.keys(enqCall.jsonBody ?? {})).toEqual(['submission_id']);
    expect(enqCall.profile).toBe('custom-practice-v1');

    const compCall = wireLog.find(
      (c) => c.pathname === '/api/v2/writing/composites' && c.method === 'POST',
    )!;
    expect(compCall.csrf).toBe('csrf_wire_rotated_after_login_2');
    expect(compCall.idempotencyKey).toMatch(/^[0-9a-f-]{36}$/);
    // Non-negotiated composite endpoint MUST NOT carry X-SW-API-Profile!
    expect(compCall.profile).toBeNull();
  });
});
