import { execFileSync } from 'node:child_process';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { CONSUMED_CONTRACT_META } from '@/contracts/openapi-types.generated';
import {
  createLiveSwApiClient,
  resolveAdapterBoundary,
} from '@/lib/api-client';
import {
  detectAudioMagicBytes,
  validateAudioUploadMetadataAndHeader,
} from '@/lib/audio-validation';
import {
  classifyHttpError,
  findFeatureCapability,
  isFeatureMockReady,
  parseBandScoreOrNull,
  resolveSubmissionProviderId,
  sanitizeSubmissionWirePayload,
  shouldAutoPollJob,
  validateAssessmentResponse,
  validateAuthSessionResponse,
  validateCapabilitiesResponse,
  validateCreateAssessmentResponse,
  validateCreateDisputeRequest,
  validateCreateDisputeResponse,
  validateCreateSubmissionResponse,
  validateCsrfResponse,
  validateJobStatusResponse,
  validateLogoutResponse,
} from '@/lib/contracts';
import {
  auditUiCopyDictionary,
  wcagContrastRatio,
} from '@/lib/copy-audit';
import {
  IdempotencyCoordinator,
  IsolatedDraftStore,
  MemoryStorage,
  computeStableElapsedSeconds,
  countWritingWords,
} from '@/lib/draft-idempotency';
import { StatefulFixtureEngine } from '@/lib/fixture-engine';
import {
  SYNTHETIC_QUESTION_BANK,
  UI_COPY,
  localizeApiErrorMessage,
} from '@/lib/i18n';
import { sanitizeTsvCell, serializeSafeTsv } from '@/lib/tsv-export';
import { segmentSubmissionWithEvidence } from '@/lib/unicode-evidence';

const REPO_ROOT = path.resolve(__dirname, '..', '..', '..', '..');
const BE_SHA = CONSUMED_CONTRACT_META.consumed_be_sha;

function readBeExampleJson(fileName: string): unknown {
  const buf = execFileSync(
    'git',
    ['show', `${BE_SHA}:packages/contracts/examples/${fileName}`],
    { cwd: REPO_ROOT, maxBuffer: 2 * 1024 * 1024 },
  );
  return JSON.parse(buf.toString('utf8'));
}

describe('Canonical BE sw-api-v1 contract examples & invariants', () => {
  it('validates official BE capabilities, auth, submission, assessment, job, and dispute examples', () => {
    expect(validateCsrfResponse(readBeExampleJson('auth_csrf_200.json')).ok).toBe(true);
    expect(
      validateAuthSessionResponse(readBeExampleJson('auth_login_200.json')).ok,
    ).toBe(true);
    expect(
      validateLogoutResponse(readBeExampleJson('auth_logout_200.json')).ok,
    ).toBe(true);

    const capRes = validateCapabilitiesResponse(
      readBeExampleJson('capabilities_get_200.json'),
    );
    expect(capRes.ok).toBe(true);
    if (capRes.ok) {
      const t2 = findFeatureCapability(capRes.data, 'writing.task2.scoring');
      expect(isFeatureMockReady(t2)).toBe(false); // unavailable in B0 snapshot
    }

    expect(
      validateCreateSubmissionResponse(
        readBeExampleJson('submissions_create_201.json'),
      ).ok,
    ).toBe(true);
    expect(
      validateCreateAssessmentResponse(
        readBeExampleJson('assessments_create_202.json'),
      ).ok,
    ).toBe(true);

    const qJob = validateJobStatusResponse(
      readBeExampleJson('jobs_get_queued_200.json'),
    );
    const dJob = validateJobStatusResponse(
      readBeExampleJson('jobs_get_deferred_200.json'),
    );
    const sJob = validateJobStatusResponse(
      readBeExampleJson('jobs_get_succeeded_200.json'),
    );
    expect(qJob.ok && shouldAutoPollJob(qJob.data.state)).toBe(true);
    expect(dJob.ok && shouldAutoPollJob(dJob.data.state)).toBe(false);
    expect(sJob.ok && shouldAutoPollJob(sJob.data.state)).toBe(false);

    expect(
      validateAssessmentResponse(readBeExampleJson('assessments_get_200.json')).ok,
    ).toBe(true);

    const incRes = validateAssessmentResponse(
      readBeExampleJson('assessments_get_incomplete_200.json'),
    );
    expect(incRes.ok).toBe(true);
    if (incRes.ok) {
      expect(incRes.data.overall_estimate).toBeNull();
    }

    const spkRes = validateAssessmentResponse(
      readBeExampleJson('assessments_get_speaking_audio_example.json'),
    );
    expect(spkRes.ok).toBe(true);
    if (spkRes.ok) {
      expect(spkRes.data.overall_estimate).toBeNull();
      expect(spkRes.data.criteria.find((c) => c.code === 'P')?.band).toBeNull();
    }

    expect(
      validateCreateDisputeRequest(
        readBeExampleJson('disputes_create_self_report_request.json'),
      ).ok,
    ).toBe(true);
    expect(
      validateCreateDisputeRequest(
        readBeExampleJson('disputes_create_observable_error_request.json'),
      ).ok,
    ).toBe(true);
    expect(
      validateCreateDisputeRequest(
        readBeExampleJson('disputes_create_human_same_submission_request.json'),
      ).ok,
    ).toBe(true);
    expect(
      validateCreateDisputeResponse(
        readBeExampleJson('disputes_create_201.json'),
      ).ok,
    ).toBe(true);
  });

  it('rejects BandScore 0 (nullable band != 0) and classifies 409 result_not_ready, 429, and 503', () => {
    expect(parseBandScoreOrNull(null, 'band')).toEqual({ ok: true, data: null });
    expect(parseBandScoreOrNull(6.5, 'band')).toEqual({ ok: true, data: 6.5 });
    expect(parseBandScoreOrNull(0, 'band').ok).toBe(false);
    expect(parseBandScoreOrNull(6.25, 'band').ok).toBe(false);

    const notReady = classifyHttpError({
      httpStatus: 409,
      rawText: JSON.stringify(readBeExampleJson('error_409_result_not_ready.json')),
    });
    expect(notReady.category).toBe('result_not_ready');
    expect(notReady.retryable).toBe(true);

    const conflict = classifyHttpError({
      httpStatus: 409,
      rawText: JSON.stringify(
        readBeExampleJson('error_409_idempotency_conflict.json'),
      ),
    });
    expect(conflict.category).toBe('conflict');
    expect(conflict.retryable).toBe(false);

    const rateLim = classifyHttpError({
      httpStatus: 429,
      rawText: JSON.stringify(readBeExampleJson('error_429_rate_limited.json')),
      retryAfterHeader: '30',
    });
    expect(rateLim.category).toBe('rate_limited');
    expect(rateLim.retryAfterSeconds).toBe(30);

    const unavail = classifyHttpError({
      httpStatus: 503,
      rawText: JSON.stringify(
        readBeExampleJson('error_503_service_unavailable.json'),
      ),
    });
    expect(unavail.category).toBe('provider_unavailable');
  });
});

describe('Unicode code-point [start, end) verifier against BE unicode_crlf_submission.json', () => {
  it('matches exact UTF-16 code unit diagnostics across non-BMP emoji, Vietnamese NFD marks, and CRLF', () => {
    const fixture = readBeExampleJson('unicode_crlf_submission.json') as {
      submission_request: { answer: string };
      assessment_response: {
        evidence: {
          id: string;
          kind: 'text';
          criterion: string;
          quote: string;
          start: number;
          end: number;
        }[];
      };
      offset_diagnostics: {
        evidence_id: string;
        code_point_start: number;
        code_point_end: number;
        utf16_code_unit_start: number;
        utf16_code_unit_end: number;
      }[];
    };

    const rawAnswer = fixture.submission_request.answer;
    const segmented = segmentSubmissionWithEvidence(
      rawAnswer,
      fixture.assessment_response.evidence,
      'ev-cc-crlf-3',
    );

    expect(segmented.failures).toHaveLength(0);
    expect(segmented.validSpans).toHaveLength(4);

    for (const diag of fixture.offset_diagnostics) {
      const span = segmented.validSpans.find((s) => s.id === diag.evidence_id);
      expect(span).toBeDefined();
      expect(span?.start).toBe(diag.code_point_start);
      expect(span?.end).toBe(diag.code_point_end);
      expect(span?.startUtf16).toBe(diag.utf16_code_unit_start);
      expect(span?.endUtf16).toBe(diag.utf16_code_unit_end);
    }

    // Lossless text node reconstruction preserving CRLF and NFD combining characters
    expect(segmented.segments.map((s) => s.text).join('')).toBe(rawAnswer);

    // Refuses fabricated or off-by-one span without highlighting wrong text
    const withFabricated = segmentSubmissionWithEvidence(rawAnswer, [
      ...fixture.assessment_response.evidence,
      {
        id: 'ev-hallucinated',
        criterion: 'TR',
        quote: 'Non-existent clause',
        start: 10,
        end: 29,
      },
    ]);
    expect(withFabricated.validSpans).toHaveLength(4);
    expect(withFabricated.failures).toHaveLength(1);
    expect(withFabricated.failures[0]?.errorCode).toBe('QUOTE_MISMATCH');
  });
});

describe('Draft isolation, Idempotency-Key single-flight, TSV safety, and Anti-Slop copy/contrast audit', () => {
  it('isolates User A vs User B drafts, wipes on logout, and deduplicates double-submit races', async () => {
    const storage = new MemoryStorage();
    let now = 50_000;
    const store = new IsolatedDraftStore({
      storage,
      ttlMs: 10_000,
      now: () => now,
    });
    const idemp = new IdempotencyCoordinator({ storage, now: () => now });

    const scopeA = {
      userId: 'user_A',
      skill: 'writing' as const,
      task: 'task2',
      promptId: 'wt2-urban-transit-01',
    };
    const scopeB = {
      userId: 'user_B',
      skill: 'writing' as const,
      task: 'task2',
      promptId: 'wt2-urban-transit-01',
    };

    store.saveDraft(scopeA, {
      mode: 'daily',
      promptText: 'Prompt',
      answerText: 'User A private draft.',
      status: 'saved_local',
    });

    expect(store.loadDraft(scopeB)).toBeNull();
    expect(store.loadDraft(scopeA)?.answerText).toBe('User A private draft.');

    const i1 = idemp.getOrMintIntent(scopeA, {
      mode: 'daily',
      prompt: 'Prompt',
      answer: 'User A private draft.',
    });
    const i2 = idemp.getOrMintIntent(scopeA, {
      mode: 'daily',
      prompt: 'Prompt',
      answer: 'User A private draft.',
    });
    expect(i2.submissionKey).toBe(i1.submissionKey);

    let executions = 0;
    const [a, b] = await Promise.all([
      idemp.runSingleFlight(scopeA, async () => {
        executions += 1;
        await new Promise((r) => setTimeout(r, 15));
        return 'ok';
      }),
      idemp.runSingleFlight(scopeA, async () => {
        executions += 1;
        return 'duplicate';
      }),
    ]);
    expect(executions).toBe(1);
    expect(a).toBe('ok');
    expect(b).toBe('ok');

    store.wipeOnLogout('user_A');
    expect(store.loadDraft(scopeA)).toBeNull();

    expect(countWritingWords('Clear topic sentence.\r\nSecond paragraph!')).toBe(5);
    expect(computeStableElapsedSeconds(1000, 4000, 8500, true)).toBe(11);
  });

  it('enforces live vs fixture boundary, StatefulFixtureEngine non-mutating disputes, TSV safety, and WCAG AA tokens', async () => {
    expect(
      resolveAdapterBoundary({
        nodeEnv: 'production',
        publicApiMode: 'fixture',
      }).mode,
    ).toBe('live');

    const liveDown = createLiveSwApiClient({
      baseUrl: 'http://127.0.0.1:59998',
      fetchFn: async () => {
        throw new TypeError('ECONNREFUSED');
      },
    });
    const capErr = await liveDown.getCapabilities();
    expect(capErr.ok).toBe(false);

    const engine = new StatefulFixtureEngine();
    const fxClient = engine.createClient();
    const sub = await fxClient.createSubmission(
      {
        skill: 'writing',
        task: 'task2',
        mode: 'daily',
        prompt: 'Discuss urban transit.',
        answer: 'Short synthetic essay with under 250 words for testing.',
        consent: { cloud_text: true },
      },
      'sub-k1',
    );
    expect(sub.ok).toBe(true);
    if (!sub.ok) return;

    const ass = await fxClient.createAssessment(
      { submission_id: sub.data.submission_id },
      'ass-k1',
    );
    expect(ass.ok).toBe(true);
    if (!ass.ok) return;

    await fxClient.getJobStatus(ass.data.job_id);
    await fxClient.getJobStatus(ass.data.job_id);
    const resBefore = await fxClient.getAssessmentResult(ass.data.assessment_id);
    expect(resBefore.ok).toBe(true);
    if (!resBefore.ok) return;

    const dsp = await fxClient.createDispute(
      ass.data.assessment_id,
      {
        criterion: 'TR',
        reason: 'prior_band_7',
        description: 'I previously scored 7.0 on IELTS Writing.',
        reference_kind: 'self_report',
        reported_band: 7.0,
      },
      'dsp-k1',
    );
    expect(dsp.ok).toBe(true);
    if (dsp.ok) {
      expect(dsp.data.classification).toBe('unverified_dispute');
    }

    const resAfter = await fxClient.getAssessmentResult(ass.data.assessment_id);
    expect(resAfter.ok && resAfter.data.overall_estimate).toBe(
      resBefore.data.overall_estimate,
    );

    expect(sanitizeTsvCell('=SUM(A1:A2)')).toBe("'=SUM(A1:A2)");
    expect(serializeSafeTsv(['Word'], [['+hack']])).toBe("Word\n'+hack");

    // Mathematical WCAG AA check (>= 4.5:1)
    expect(wcagContrastRatio('#172B32', '#FAF8F1')).toBeGreaterThan(13);
    expect(wcagContrastRatio('#115B57', '#FAF8F1')).toBeGreaterThan(7);

    // Zero em-dashes in UI copy and synthetic bank (including English guidanceEn)
    expect(auditUiCopyDictionary(UI_COPY)).toEqual([]);
    expect(auditUiCopyDictionary(SYNTHETIC_QUESTION_BANK)).toEqual([]);
  });

  it('covers QA Round 1 regressions: stale submissionId invalidation, experimental mock gate, audio magic bytes, and localized network errors', () => {
    // FE-QA-002: invalidateIntent clears stale cached submissionId after 404 not_found
    const storage = new MemoryStorage();
    const idemp = new IdempotencyCoordinator({ storage, now: () => 90_000 });
    const scope = {
      userId: 'user_A',
      skill: 'writing' as const,
      task: 'task2',
      promptId: 'wt2-urban-transit-01',
    };
    const initial = idemp.getOrMintIntent(scope, {
      mode: 'daily',
      prompt: 'Prompt',
      answer: 'Body text',
    });
    idemp.recordSubmissionAccepted(scope, 'stale-sub-id-001');
    expect(
      idemp.getOrMintIntent(scope, {
        mode: 'daily',
        prompt: 'Prompt',
        answer: 'Body text',
      }).submissionId,
    ).toBe('stale-sub-id-001');

    idemp.invalidateIntent(scope);
    const reminted = idemp.getOrMintIntent(scope, {
      mode: 'daily',
      prompt: 'Prompt',
      answer: 'Body text',
    });
    expect(reminted.submissionId).toBeNull();
    expect(reminted.submissionKey).not.toBe(initial.submissionKey);

    // FE-QA-003: findFeatureCapability matches by (skill, task) fallback and rejects experimental for Mock
    const capRes = validateCapabilitiesResponse({
      contract_version: 'sw-api-v1',
      features: [
        {
          id: 'writing_task2',
          skill: 'writing',
          task: 'task2',
          status: 'experimental',
          reason: 'Calibration pending; Mock disabled.',
          modes: ['daily', 'advanced'],
        },
      ],
      providers: [],
    });
    expect(capRes.ok).toBe(true);
    if (capRes.ok) {
      const matched = findFeatureCapability(
        capRes.data,
        'writing.task2.scoring',
        'writing',
        'task2',
      );
      expect(matched?.id).toBe('writing_task2');
      expect(isFeatureMockReady(matched)).toBe(false);
    }

    // FE-QA-006: localizeApiErrorMessage translates raw fetch TypeError into localized VI/EN copy
    const netErr = {
      category: 'network_unreachable' as const,
      httpStatus: null,
      code: 'network_unreachable',
      message: 'Failed to fetch',
      retryable: true,
      requestId: null,
      retryAfterSeconds: null,
      details: [],
    };
    const viMsg = localizeApiErrorMessage(netErr, 'vi');
    const enMsg = localizeApiErrorMessage(netErr, 'en');
    expect(viMsg).toContain('Không thể kết nối');
    expect(viMsg).not.toContain('Failed to fetch');
    expect(enMsg).toContain('Unable to reach the scoring server');
    expect(enMsg).not.toContain('Failed to fetch');

    // FE-QA-007: strict audio upload MIME + container magic-byte validation
    const validWavHeader = new Uint8Array([
      0x52, 0x49, 0x46, 0x46, 0x24, 0x00, 0x00, 0x00, 0x57, 0x41, 0x56, 0x45,
    ]);
    const validWebmHeader = new Uint8Array([0x1a, 0x45, 0xdf, 0xa3, 0x9f, 0x42]);
    expect(detectAudioMagicBytes(validWavHeader)).toBe('wav');
    expect(detectAudioMagicBytes(validWebmHeader)).toBe('webm');

    // Disguised text/plain with .wav extension MUST fail even if header were faked
    expect(
      validateAudioUploadMetadataAndHeader({
        fileName: 'disguised-text.wav',
        mimeType: 'text/plain',
        byteSize: 12,
        headerBytes: validWavHeader,
      }),
    ).toEqual({ ok: false, reasonCode: 'disallowed_mime' });

    // Claimed audio/wav with plain text bytes MUST fail magic-byte check
    expect(
      validateAudioUploadMetadataAndHeader({
        fileName: 'not-audio.wav',
        mimeType: 'audio/wav',
        byteSize: 9,
        headerBytes: new TextEncoder().encode('not audio'),
      }),
    ).toEqual({ ok: false, reasonCode: 'invalid_magic_bytes' });

    // Valid WAV MIME + valid RIFF/WAVE header passes header stage
    expect(
      validateAudioUploadMetadataAndHeader({
        fileName: 'clean-sample.wav',
        mimeType: 'audio/wav',
        byteSize: 44,
        headerBytes: validWavHeader,
      }),
    ).toEqual({ ok: true, format: 'wav' });

    // FE-QA-011: resolveSubmissionProviderId avoids forcing unavailable 'gemini' against live BE
    expect(
      resolveSubmissionProviderId({
        adapterMode: 'fixture',
        cloudConsent: true,
        capabilities: null,
      }),
    ).toBe('gemini');
    expect(
      resolveSubmissionProviderId({
        adapterMode: 'fixture',
        cloudConsent: false,
        capabilities: null,
      }),
    ).toBe('deterministic-synthetic-stub');

    const liveNoCloudKeysCaps = validateCapabilitiesResponse({
      contract_version: 'sw-api-v1',
      features: [],
      providers: [
        {
          provider_id: 'gemini',
          modality: 'text',
          status: 'unavailable',
          reason: 'GEMINI_API_KEY not configured.',
          requires_cloud_consent: true,
          supports_byok: true,
        },
        {
          provider_id: 'deterministic-synthetic-stub',
          modality: 'text',
          status: 'experimental',
          reason: 'Server fallback examiner active.',
          requires_cloud_consent: false,
          supports_byok: false,
        },
      ],
    });
    expect(liveNoCloudKeysCaps.ok).toBe(true);
    if (liveNoCloudKeysCaps.ok) {
      const resolvedCloud = resolveSubmissionProviderId({
        adapterMode: 'live',
        cloudConsent: true,
        capabilities: liveNoCloudKeysCaps.data,
      });
      expect(resolvedCloud).toBeUndefined();

      // Wire payload omits provider_id completely so BE build_examiner_resolver picks active provider
      const wire = sanitizeSubmissionWirePayload({
        skill: 'writing',
        task: 'task2',
        mode: 'daily',
        prompt: 'Discuss transit.',
        answer: 'Synthetic essay text.',
        consent: { cloud_text: true },
        provider_id: resolvedCloud,
        locale: 'vi',
      });
      expect('provider_id' in wire).toBe(false);

      expect(
        resolveSubmissionProviderId({
          adapterMode: 'live',
          cloudConsent: false,
          capabilities: liveNoCloudKeysCaps.data,
        }),
      ).toBe('deterministic-synthetic-stub');
    }

    const liveGroqReadyCaps = validateCapabilitiesResponse({
      contract_version: 'sw-api-v1',
      features: [],
      providers: [
        {
          provider_id: 'gemini',
          modality: 'text',
          status: 'unavailable',
          reason: 'GEMINI_API_KEY unset.',
          requires_cloud_consent: true,
          supports_byok: true,
        },
        {
          provider_id: 'groq',
          modality: 'text',
          status: 'ready',
          reason: 'Groq examiner active.',
          requires_cloud_consent: true,
          supports_byok: false,
        },
      ],
    });
    expect(liveGroqReadyCaps.ok).toBe(true);
    if (liveGroqReadyCaps.ok) {
      expect(
        resolveSubmissionProviderId({
          adapterMode: 'live',
          cloudConsent: true,
          capabilities: liveGroqReadyCaps.data,
        }),
      ).toBe('groq');
    }
  });
});
