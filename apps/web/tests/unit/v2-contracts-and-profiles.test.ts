import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  SW_API_V2_AUDIO_ARTIFACT_LIMIT_BYTES,
  SW_API_V2_CONTRACT_ID,
  SW_API_V2_DEFAULT_JSON_LIMIT_BYTES,
  SW_API_V2_VISUAL_ASSET_LIMIT_BYTES,
  type SpeakingAudioUploadMultipartRequest,
} from '@/contracts/v2/sw-api-v2.types';
import {
  SW_API_V2_NEGOTIATED_OPERATIONS,
  buildCreateAssessmentV2Payload,
  buildSpeakingSubmissionV2Payload,
  buildWritingCompositeV2Payload,
  buildWritingSubmissionV2Payload,
  classifyV2HttpError,
  doesV2OperationNegotiateProfile,
  validateAdminProvidersV2,
  validateAssessmentHistoryV2,
  validateAssessmentV2,
  validateAudioArtifactV2,
  validateAuthSessionV2,
  validateBandScoreOrNullV2,
  validateByokConnectionListV2,
  validateByokConnectionV2,
  validateByokDisconnectV2,
  validateByokVerifyV2,
  validateCapabilitiesV2,
  validateCreateAssessmentReceiptV2,
  validateCreateDisputeV2,
  validateCreateSubmissionReceiptV2,
  validateCsrfV2,
  validateDeleteQuestionV2,
  validateDisputeListV2,
  validateJobStatusV2,
  validateLogoutV2,
  validateMediaDeleteReceiptV2,
  validatePrivacyDeleteV2,
  validatePrivacyExportV2,
  validateQuestionBankItemV2,
  validateQuestionBankListV2,
  validateSubmissionHistoryV2,
  validateSubmissionSnapshotV2,
  validateUserPreferencesV2,
  validateVisualAssetV2,
  validateWritingCompositeV2,
} from '@/contracts/v2/validators';
import { LiveSwApiV2Client } from '@/services/sw-api-v2-client';

const contractRoot = path.resolve(__dirname, '../fixtures/backend-contracts');
const v1ContractDir = path.join(contractRoot, 'v1');
const v2ContractDir = path.join(contractRoot, 'v2');

function sha256File(filePath: string): string {
  return crypto
    .createHash('sha256')
    .update(fs.readFileSync(filePath))
    .digest('hex');
}

describe('Pinned Backend Contract Integrity & Profile Negotiation (sw-api-v2 @ e790551)', () => {
  it('verifies exact SHA-256 checksums of pinned V1 and V2 e790551 contract bundles', () => {
    expect(sha256File(path.join(v1ContractDir, 'openapi.json'))).toBe(
      '64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e',
    );
    expect(sha256File(path.join(v2ContractDir, 'openapi.json'))).toBe(
      '23d0f3627aa564febcb361f9e100c168a1bae0e2acbae2d111591ac9ddaf33fd',
    );
    expect(sha256File(path.join(v2ContractDir, 'contract-v2.lock'))).toBe(
      '119b0e686648536716bf4ea97a5ef49e8d9c6e24dbc73880009bc0cbadb9eb3e',
    );
    expect(
      sha256File(path.join(v2ContractDir, 'generated/sw-api-v2.types.ts')),
    ).toBe('46bb0d59f3cb4377cbbd2a00ca307ddab2b102155de1419ceef56795b1ff9f20');
    expect(
      sha256File(path.join(v2ContractDir, 'generated/sw-api-v2.schemas.json')),
    ).toBe('1d265ddd7bfaa4616bc96c86fead577670a0717db54fb3f7084b3301aa60f37e');
  });

  it('compile-checks and verifies generated consumer exports and endpoint byte limits', () => {
    expect(SW_API_V2_CONTRACT_ID).toBe('sw-api-v2');
    expect(SW_API_V2_DEFAULT_JSON_LIMIT_BYTES).toBe(65536);
    expect(SW_API_V2_VISUAL_ASSET_LIMIT_BYTES).toBe(5242880);
    expect(SW_API_V2_AUDIO_ARTIFACT_LIMIT_BYTES).toBe(26214400);

    const multipartSample: SpeakingAudioUploadMultipartRequest = {
      file: new Blob(['RIFF'], { type: 'audio/wav' }),
      part: 'part1',
      question_id: 'spk-p1-neighborhood-01',
      question_version: 'v1',
      source_recording: 'microphone_live',
    };
    expect(multipartSample.part).toBe('part1');
  });

  it('matches all 34 paths, 43 HTTP operations, and exact 17 X-SW-API-Profile negotiated operations against OpenAPI source', () => {
    const openapi = JSON.parse(
      fs.readFileSync(path.join(v2ContractDir, 'openapi.json'), 'utf8'),
    ) as {
      paths: Record<
        string,
        Record<string, { parameters?: Array<{ name?: string; $ref?: string }> }>
      >;
    };

    const pathKeys = Object.keys(openapi.paths);
    expect(pathKeys.length).toBe(34);

    const allOps: string[] = [];
    const specNegotiatedOps: string[] = [];
    const httpMethods = new Set(['get', 'post', 'patch', 'put', 'delete']);

    for (const [routePath, methodsObj] of Object.entries(openapi.paths)) {
      for (const [method, opDef] of Object.entries(methodsObj)) {
        if (!httpMethods.has(method.toLowerCase())) continue;
        const opKey = `${method.toUpperCase()} ${routePath}`;
        allOps.push(opKey);
        const params = opDef.parameters ?? [];
        const hasProfileParam = params.some(
          (p) =>
            p.name === 'X-SW-API-Profile' ||
            (typeof p.$ref === 'string' && p.$ref.includes('ApiProfile')),
        );
        if (hasProfileParam) {
          specNegotiatedOps.push(opKey);
        }
      }
    }

    expect(allOps.length).toBe(43);
    expect(specNegotiatedOps.length).toBe(17);
    expect(new Set(specNegotiatedOps)).toEqual(SW_API_V2_NEGOTIATED_OPERATIONS);

    expect(
      doesV2OperationNegotiateProfile(
        'GET',
        '/api/v2/assessments/0195f8d0-1000-7000-8000-000000000123',
      ),
    ).toBe(true);
    expect(
      doesV2OperationNegotiateProfile(
        'POST',
        '/api/v2/jobs/0195f8d0-1000-7000-8000-000000000456/retry',
      ),
    ).toBe(true);
    expect(
      doesV2OperationNegotiateProfile(
        'GET',
        '/api/v2/questions?source=all&skill=writing',
      ),
    ).toBe(true);
    expect(
      doesV2OperationNegotiateProfile('POST', '/api/v2/writing/composites'),
    ).toBe(false);
    expect(
      doesV2OperationNegotiateProfile('POST', '/api/v2/byok/connections'),
    ).toBe(false);
    expect(
      doesV2OperationNegotiateProfile(
        'DELETE',
        '/api/v2/questions/0195f8d0-1000-7000-8000-000000000789',
      ),
    ).toBe(false);
  });

  it('validates all 33 pinned V2 OpenAPI examples and all 30 pinned V1 examples explicitly without error', () => {
    const v2ExDir = path.join(v2ContractDir, 'examples');
    const v2Files = fs
      .readdirSync(v2ExDir)
      .filter((f) => f.endsWith('.json'))
      .sort();
    expect(v2Files.length).toBe(33);

    const responseValidators: Record<
      string,
      (raw: unknown) => { ok: boolean; reason?: string }
    > = {
      'assessment_create_v2_202.json': validateCreateAssessmentReceiptV2,
      'assessment_history_v2_200.json': validateAssessmentHistoryV2,
      'assessment_speaking_pa_provisional_200.json': validateAssessmentV2,
      'assessment_speaking_transcript_only_incomplete_200.json': validateAssessmentV2,
      'assessment_writing_academic_incomplete_200.json': validateAssessmentV2,
      'assessment_writing_academic_provisional_200.json': validateAssessmentV2,
      'auth_me_v2_200.json': validateAuthSessionV2,
      'byok_connection_201.json': validateByokConnectionV2,
      'byok_disconnect_200.json': validateByokDisconnectV2,
      'byok_verify_200.json': validateByokVerifyV2,
      'capabilities_v2_200.json': validateCapabilitiesV2,
      'job_v2_deferred_200.json': validateJobStatusV2,
      'privacy_delete_receipt_200.json': validatePrivacyDeleteV2,
      'privacy_export_v2_200.json': validatePrivacyExportV2,
      'question_bank_item_201.json': validateQuestionBankItemV2,
      'speaking_audio_artifact_201.json': validateAudioArtifactV2,
      'submission_create_v2_201.json': validateCreateSubmissionReceiptV2,
      'writing_composite_201.json': validateWritingCompositeV2,
      'writing_visual_asset_201.json': validateVisualAssetV2,
    };

    for (const fileName of v2Files) {
      const payload = JSON.parse(
        fs.readFileSync(path.join(v2ExDir, fileName), 'utf8'),
      ) as Record<string, unknown>;

      if (fileName in responseValidators) {
        const res = responseValidators[fileName]!(payload);
        expect(res.ok, `${fileName}: ${res.reason ?? ''}`).toBe(true);
      } else if (fileName.startsWith('error_v2_')) {
        const status = fileName.includes('403') ? 403 : 422;
        const classified = classifyV2HttpError({
          httpStatus: status,
          body: payload,
        });
        expect(classified.httpStatus).toBe(status);
        expect(classified.userTitleVi.length).toBeGreaterThan(5);
      } else if (fileName === 'assessment_create_v2_request.json') {
        expect(Object.keys(payload)).toEqual(['submission_id']);
      } else {
        // Request payload examples: verify no forbidden V1/legacy fields leak
        expect('question_source' in payload).toBe(false);
        expect('assessment_mode' in payload).toBe(false);
      }
    }

    // Verify all 30 frozen V1 JSON examples parse cleanly and remain untouched
    const v1ExDir = path.join(v1ContractDir, 'examples');
    const v1Files = fs
      .readdirSync(v1ExDir)
      .filter((f) => f.endsWith('.json'))
      .sort();
    expect(v1Files.length).toBe(30);
    for (const fileName of v1Files) {
      const parsed = JSON.parse(
        fs.readFileSync(path.join(v1ExDir, fileName), 'utf8'),
      );
      expect(parsed).toBeTypeOf('object');
    }
  });

  it('enforces strict positive + negative controls on band scores, nullability, secret redaction, and builders', () => {
    expect(validateBandScoreOrNullV2(null)).toEqual({ ok: true, data: null });
    expect(validateBandScoreOrNullV2(6.5)).toEqual({ ok: true, data: 6.5 });
    expect(validateBandScoreOrNullV2(1.0)).toEqual({ ok: true, data: 1.0 });
    expect(validateBandScoreOrNullV2(9.0)).toEqual({ ok: true, data: 9.0 });

    expect(validateBandScoreOrNullV2(0).ok).toBe(false);
    expect(validateBandScoreOrNullV2(0.5).ok).toBe(false);
    expect(validateBandScoreOrNullV2(9.5).ok).toBe(false);
    expect(validateBandScoreOrNullV2(6.3).ok).toBe(false);

    const incompleteWrtEx = JSON.parse(
      fs.readFileSync(
        path.join(
          v2ContractDir,
          'examples/assessment_writing_academic_incomplete_200.json',
        ),
        'utf8',
      ),
    );
    expect(validateAssessmentV2(incompleteWrtEx).ok).toBe(true);
    // Reject missing/unverified visual grounding if overall_estimate is non-null
    expect(
      validateAssessmentV2({ ...incompleteWrtEx, overall_estimate: 7.0 }).ok,
    ).toBe(false);

    // Reject single_question assessment if overall_estimate is non-null
    const spkIncompleteEx = JSON.parse(
      fs.readFileSync(
        path.join(
          v2ContractDir,
          'examples/assessment_speaking_transcript_only_incomplete_200.json',
        ),
        'utf8',
      ),
    );
    expect(
      validateAssessmentV2({
        ...spkIncompleteEx,
        assessment_scope: 'single_question',
        overall_estimate: null,
      }).ok,
    ).toBe(true);
    expect(
      validateAssessmentV2({
        ...spkIncompleteEx,
        assessment_scope: 'single_question',
        overall_estimate: 6.5,
      }).ok,
    ).toBe(false);

    // Reject secret leak in BYOK or Capabilities responses
    const byokEx = JSON.parse(
      fs.readFileSync(
        path.join(v2ContractDir, 'examples/byok_connection_201.json'),
        'utf8',
      ),
    );
    expect(
      validateByokConnectionV2({ ...byokEx, api_key: 'leaked-raw-secret' }).ok,
    ).toBe(false);
    expect(
      validateByokConnectionV2({ ...byokEx, masked_key: '123456' }).ok,
    ).toBe(false);

    // Enqueue payload MUST contain ONLY { submission_id }
    const enq = buildCreateAssessmentV2Payload('sub-123');
    expect(enq.ok).toBe(true);
    if (enq.ok) {
      expect(Object.keys(enq.data)).toEqual(['submission_id']);
    }

    // Writing builder: GT letter positive control & >64 KiB negative control
    const validWrt = buildWritingSubmissionV2Payload({
      kind: 'gt_task1',
      mode: 'daily',
      prompt: 'Write a letter to your library director...',
      answer: 'Dear Sir or Madam, I am writing to request extended hours.',
      consent: { cloud_text: true, cloud_image: false },
      gtLetterContext: {
        purpose: 'Request evening study hours',
        expected_register: 'formal',
        required_bullets: ['Explain schedule constraint', 'Suggest evening days'],
      },
      useExtendedProfile: true,
    });
    expect(validWrt.ok).toBe(true);
    if (validWrt.ok) {
      expect('question_source' in validWrt.data).toBe(false);
      expect(validWrt.data.task_subtype).toBe('gt_letter');
    }

    const hugeWrt = buildWritingSubmissionV2Payload({
      kind: 'task2',
      module: 'academic',
      mode: 'daily',
      prompt: 'Discuss both views.',
      answer: 'word '.repeat(14000),
      consent: { cloud_text: true, cloud_image: false },
      useExtendedProfile: true,
    });
    expect(hugeWrt.ok).toBe(false);

    // Speaking builder negative controls
    expect(
      buildSpeakingSubmissionV2Payload({
        task: 'part2',
        mode: 'daily',
        assessmentScope: 'single_question',
        useExtendedProfile: true,
        consent: { cloud_text: true, cloud_audio: true },
        parts: [
          {
            part: 'part2',
            prompt: 'Cue card',
            audioArtifactId: 'aud-1',
            questionItemId: 'q1',
          },
        ],
      }).ok,
    ).toBe(false);

    expect(
      buildSpeakingSubmissionV2Payload({
        task: 'speaking_full',
        mode: 'daily',
        assessmentScope: 'full_speaking',
        useExtendedProfile: true,
        consent: { cloud_text: true, cloud_audio: true },
        parts: [
          { part: 'part1', prompt: 'P1', audioArtifactId: 'same-aud' },
          { part: 'part2', prompt: 'P2', audioArtifactId: 'same-aud' },
          { part: 'part3', prompt: 'P3', audioArtifactId: 'aud-3' },
        ],
      }).ok,
    ).toBe(false);

    expect(validateCsrfV2({ csrf_token: 'tok_123' }).ok).toBe(true);
    expect(validateLogoutV2({ status: 'logged_out' }).ok).toBe(true);
    expect(
      validateUserPreferencesV2({
        preferred_locale: 'vi',
        default_cloud_text_consent: true,
        default_cloud_image_consent: false,
        default_cloud_audio_consent: true,
      }).ok,
    ).toBe(true);
    expect(validateQuestionBankListV2({ items: [] }).ok).toBe(true);
    expect(
      validateDeleteQuestionV2({ question_id: 'q1', deleted: true }).ok,
    ).toBe(true);
    expect(
      validateMediaDeleteReceiptV2({ asset_id: 'a1', db_deleted: true }).ok,
    ).toBe(true);
    expect(validateSubmissionHistoryV2({ items: [] }).ok).toBe(true);
    expect(
      validateSubmissionSnapshotV2({
        submission_id: 'sub_1',
        skill: 'writing',
        task: 'task2',
      }).ok,
    ).toBe(true);
    expect(validateByokConnectionListV2({ items: [byokEx] }).ok).toBe(true);
    expect(validateDisputeListV2({ items: [] }).ok).toBe(true);
    expect(
      validateCreateDisputeV2({
        dispute_id: 'disp_1',
        status: 'unverified_dispute',
        classification: 'observable_defect_triage',
      }).ok,
    ).toBe(true);
    expect(
      validateAdminProvidersV2({
        providers: [],
        queue_summary: { queued: 0, processing: 0, deferred: 0, failed: 0 },
        calibration_registry_count: 0,
        accuracy_status: 'not_measured',
      }).ok,
    ).toBe(true);
    expect(
      buildWritingCompositeV2Payload({
        task1AssessmentId: 'same_id',
        task2AssessmentId: 'same_id',
      }).ok,
    ).toBe(false);
  });

  it('verifies LiveSwApiV2Client profile header consistency, extended 404 probe, CSRF rotation, and authEpoch isolation', async () => {
    const calls: Array<{
      url: string;
      method: string;
      headers: Headers;
      body?: string;
    }> = [];
    let getAssessmentAttempt = 0;

    const client = new LiveSwApiV2Client({
      baseUrl: 'http://127.0.0.1:59997',
      apiVersion: 'v2',
      initialProfile: 'legacy-c21',
      fetchImpl: async (input, init) => {
        const url = String(input);
        const method = init?.method ?? 'GET';
        const headers = new Headers(init?.headers);
        calls.push({
          url,
          method,
          headers,
          body: typeof init?.body === 'string' ? init.body : undefined,
        });

        if (url.endsWith('/api/v2/auth/csrf')) {
          return new Response(
            JSON.stringify({ csrf_token: 'csrf_tok_live_1' }),
            { status: 200 },
          );
        }
        if (url.includes('/api/v2/assessments/asmt_ext_1')) {
          getAssessmentAttempt += 1;
          if (headers.get('X-SW-API-Profile') !== 'custom-practice-v1') {
            return new Response(
              JSON.stringify({
                error: {
                  code: 'not_found',
                  message: 'Hidden under legacy-c21',
                  retryable: false,
                  request_id: 'req_1',
                },
              }),
              { status: 404 },
            );
          }
          const validEx = fs.readFileSync(
            path.join(
              v2ContractDir,
              'examples/assessment_speaking_pa_provisional_200.json',
            ),
            'utf8',
          );
          return new Response(validEx, { status: 200 });
        }
        if (url.endsWith('/api/v2/writing/composites')) {
          const compEx = fs.readFileSync(
            path.join(v2ContractDir, 'examples/writing_composite_201.json'),
            'utf8',
          );
          return new Response(compEx, { status: 201 });
        }
        return new Response('{}', { status: 500 });
      },
    });

    // 1. Extended profile 404 probe prevents misclassifying extended assessment as 404
    const probeRes = await client.getAssessment('asmt_ext_1');
    expect(probeRes.ok).toBe(true);
    expect(getAssessmentAttempt).toBe(2);
    expect(calls[0]?.headers.get('X-SW-API-Profile')).toBeNull();
    expect(calls[1]?.headers.get('X-SW-API-Profile')).toBe(
      'custom-practice-v1',
    );

    // 2. Non-negotiated endpoint NEVER sends X-SW-API-Profile even when activeProfile is custom-practice-v1
    client.setActiveProfile('custom-practice-v1');
    const compRes = await client.createWritingComposite({
      idempotencyKey: 'idem-comp-1',
      payload: {
        task1_assessment_id: 'a1',
        task2_assessment_id: 'a2',
      },
    });
    expect(compRes.ok).toBe(true);
    const compCall = calls.find((c) =>
      c.url.endsWith('/api/v2/writing/composites'),
    )!;
    expect(compCall.headers.get('X-CSRF-Token')).toBe('csrf_tok_live_1');
    expect(compCall.headers.get('Idempotency-Key')).toBe('idem-comp-1');
    expect(compCall.headers.get('X-SW-API-Profile')).toBeNull();

    // 3. Auth epoch bump discards stale in-flight responses immediately
    const slowClient = new LiveSwApiV2Client({
      baseUrl: 'http://127.0.0.1:59997',
      apiVersion: 'v2',
      initialProfile: 'custom-practice-v1',
      fetchImpl: async () => {
        slowClient.bumpAuthEpochAndAbortAll();
        return new Response(JSON.stringify({ csrf_token: 'late_tok' }), {
          status: 200,
        });
      },
    });
    const staleRes = await slowClient.fetchCsrf();
    expect(staleRes.ok).toBe(false);
    if (!staleRes.ok) {
      expect(staleRes.error.code).toBe('stale_auth_epoch');
    }
  });
});
