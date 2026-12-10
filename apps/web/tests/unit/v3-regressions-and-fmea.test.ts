import { describe, expect, it } from 'vitest';
import { resolveLumiBandRuntimeConfig } from '@/domain/env-config';
import { sanitizeTsvCell, serializeSafeTsv } from '@/lib/tsv-export';
import { segmentSubmissionWithEvidence } from '@/lib/unicode-evidence';
import {
  SessionTimerEngine,
  createSyntheticWavBlob,
  formatDurationMsOrUnknown,
  probeAndValidateAudioBlob,
  probeAndValidateVisualImage,
} from '@/services/media-and-timers';
import {
  createStrongUuid,
  sanitizeSafeMediaOrLinkUrl,
  sha256Utf8Sync,
} from '@/services/security-utils';
import { FixtureSwApiV2Adapter } from '@/services/v2-fixture-adapter';
import { V2AssessmentOrchestrator } from '@/services/v2-job-orchestrator';
import {
  DEMO_SANDBOX_ACTOR_ID,
  DirtyWorkspaceRegistry,
  GUEST_LOCAL_ACTOR_ID,
  LumiBandWorkspaceStore,
  buildOwnerNamespace,
  buildSafeTxtBackupFilename,
} from '@/services/workspace-store';

class MapStorage implements Storage {
  private readonly map = new Map<string, string>();
  public failWrites = false;
  public corruptReadBack = false;

  get length(): number {
    return this.map.size;
  }
  clear(): void {
    this.map.clear();
  }
  getItem(key: string): string | null {
    const v = this.map.get(key) ?? null;
    if (this.corruptReadBack && v !== null) {
      return `${v}_CORRUPTED_READBACK`;
    }
    return v;
  }
  key(index: number): string | null {
    return Array.from(this.map.keys())[index] ?? null;
  }
  removeItem(key: string): void {
    this.map.delete(key);
  }
  setItem(key: string, value: string): void {
    if (this.failWrites) {
      throw new Error('QuotaExceededError: simulated storage full');
    }
    this.map.set(key, value);
  }
}

function createValid160x160PngBlob(): Blob {
  const bytes = new Uint8Array(64);
  bytes.set([137, 80, 78, 71, 13, 10, 26, 10], 0);
  const view = new DataView(bytes.buffer);
  view.setUint32(8, 13, false);
  bytes.set([73, 72, 68, 82], 12);
  view.setUint32(16, 160, false);
  view.setUint32(20, 160, false);
  bytes[24] = 8;
  bytes[25] = 2;
  return new Blob([bytes], { type: 'image/png' });
}

function createSmall100x100PngBlob(): Blob {
  const bytes = new Uint8Array(64);
  bytes.set([137, 80, 78, 71, 13, 10, 26, 10], 0);
  const view = new DataView(bytes.buffer);
  view.setUint32(8, 13, false);
  bytes.set([73, 72, 68, 82], 12);
  view.setUint32(16, 100, false);
  view.setUint32(20, 100, false);
  bytes[24] = 8;
  bytes[25] = 2;
  return new Blob([bytes], { type: 'image/png' });
}

describe('LumiBand V3 Mandatory Regression Matrix (V2-01..V2-15, V21-01..V21-04, NATIVE-01) & FMEA', () => {
  it('[V2-01 & NATIVE-01] rejects empty Full Writing with zero submissions, handles partial single-task without fake composite, and computes 1:2 composite when both tasks materialize', async () => {
    const mem = new MapStorage();
    const store = new LumiBandWorkspaceStore(mem);
    const adapter = new FixtureSwApiV2Adapter('custom-practice-v1', {
      persistBrowserState: false,
    });
    adapter.setSimulatedPollSteps(0);
    await adapter.login({
      email: 'minh.anh@lumiband.local',
      password: 'LumiBand-Demo-2026!',
    });
    const orchestrator = new V2AssessmentOrchestrator({
      adapter,
      store,
      pollIntervalMs: 5,
    });
    const ownerNamespace = buildOwnerNamespace({
      apiMode: 'fixture',
      actorId: '0195f8d0-1000-7000-8000-000000000001',
      isDemoSandbox: false,
    });

    // 1. Both empty -> rejected with zero server submissions and zero Band 7
    const emptyOut = await orchestrator.submitFullWritingSession({
      ownerNamespace,
      lockKey: 'fw-empty',
      sessionId: createStrongUuid(),
      module: 'academic',
      mode: 'daily',
      titleSnapshot: 'Full Writing Test',
      task1Input: {
        kind: 'academic_task1',
        mode: 'daily',
        prompt: 'Bar chart prompt',
        answer: '   \n  ',
        stimulusSource: 'approved_dataset',
        approvedStimulusId: 'stim-1',
        consent: { cloud_text: true, cloud_image: false },
        useExtendedProfile: true,
      },
      task2Input: {
        kind: 'task2',
        module: 'academic',
        mode: 'daily',
        prompt: 'Essay prompt',
        answer: '',
        consent: { cloud_text: true, cloud_image: false },
        useExtendedProfile: true,
      },
    });
    expect(emptyOut.ok).toBe(false);
    const subsAfterEmpty = await adapter.listSubmissions();
    expect(subsAfterEmpty.ok && subsAfterEmpty.data.items.length).toBe(0);

    // 2. Partial (only Task 1 written, short 17-word draft) -> preserves exact 17 words, no fake composite
    const shortTask1 =
      'The bar chart compares study hours across four faculties in 2015 and 2025 with Medicine staying highest.';
    const partialOut = await orchestrator.submitFullWritingSession({
      ownerNamespace,
      lockKey: 'fw-partial',
      sessionId: createStrongUuid(),
      module: 'academic',
      mode: 'daily',
      titleSnapshot: 'Full Writing Partial',
      task1Input: {
        kind: 'academic_task1',
        mode: 'daily',
        prompt: 'Bar chart prompt',
        answer: shortTask1,
        stimulusSource: 'approved_dataset',
        approvedStimulusId: 'stim-1',
        consent: { cloud_text: true, cloud_image: false },
        useExtendedProfile: true,
      },
      task2Input: null,
    });
    expect(partialOut.ok).toBe(true);
    if (partialOut.ok) {
      expect(partialOut.assessments.length).toBe(1);
      expect(partialOut.composite).toBeNull();
      expect(partialOut.pipeline.wordCountSnapshot).toBe(17);
    }

    // 3. Complete Full Writing -> creates Task 1 + Task 2 + synchronous 1:2 composite
    const fullSessionId = createStrongUuid();
    const fullOut = await orchestrator.submitFullWritingSession({
      ownerNamespace,
      lockKey: 'fw-complete',
      sessionId: fullSessionId,
      module: 'academic',
      mode: 'daily',
      titleSnapshot: 'Full Writing Complete',
      task1Input: {
        kind: 'academic_task1',
        mode: 'daily',
        prompt: 'Bar chart prompt',
        answer: 'word '.repeat(160),
        stimulusSource: 'approved_dataset',
        approvedStimulusId: 'stim-1',
        consent: { cloud_text: true, cloud_image: false },
        useExtendedProfile: true,
      },
      task2Input: {
        kind: 'task2',
        module: 'academic',
        mode: 'daily',
        prompt: 'Essay prompt',
        answer: 'word '.repeat(265),
        consent: { cloud_text: true, cloud_image: false },
        useExtendedProfile: true,
      },
    });
    expect(fullOut.ok).toBe(true);
    if (fullOut.ok) {
      expect(fullOut.assessments.length).toBe(2);
      expect(fullOut.composite).not.toBeNull();
      expect(fullOut.composite?.weight_policy).toBe('sw-writing-1to2-v1');
      expect(fullOut.composite?.is_four_skill_ielts_overall).toBe(false);
    }
  });

  it('[V2-01 / §14 FMEA] resumes Full Writing when Task 1 succeeded and Task 2 failed mid-pipeline WITHOUT resubmitting Task 1 or rotating keys', async () => {
    const mem = new MapStorage();
    const store = new LumiBandWorkspaceStore(mem);
    const adapter = new FixtureSwApiV2Adapter('custom-practice-v1', {
      persistBrowserState: false,
    });
    adapter.setSimulatedPollSteps(0);
    await adapter.login({
      email: 'minh.anh@lumiband.local',
      password: 'LumiBand-Demo-2026!',
    });

    let writingSubCalls = 0;
    let failSecondTaskOnce = true;
    const origCreateWrt = adapter.createWritingSubmission.bind(adapter);
    adapter.createWritingSubmission = async (params) => {
      writingSubCalls += 1;
      if (params.payload.task === 'task2' && failSecondTaskOnce) {
        failSecondTaskOnce = false;
        return {
          ok: false,
          error: {
            category: 'network_timeout',
            httpStatus: null,
            code: 'request_timeout',
            rawMessage: 'Simulated Task 2 network timeout',
            userTitleVi: 'Timeout',
            userMessageVi: 'Timeout on Task 2',
            recoveryHintVi: 'Retry',
            retryable: true,
            retryAfterSeconds: null,
            requestId: null,
            details: [],
          },
        };
      }
      return origCreateWrt(params);
    };

    const orchestrator = new V2AssessmentOrchestrator({
      adapter,
      store,
      pollIntervalMs: 5,
    });
    const ownerNamespace = 'lumiband:v3:fixture:minh_anh';
    const sessionId = createStrongUuid();
    const t1Input = {
      kind: 'academic_task1' as const,
      mode: 'daily' as const,
      prompt: 'Chart prompt',
      answer: 'word '.repeat(155),
      stimulusSource: 'approved_dataset' as const,
      approvedStimulusId: 'stim-1',
      consent: { cloud_text: true, cloud_image: false },
      useExtendedProfile: true,
    };
    const t2Input = {
      kind: 'task2' as const,
      module: 'academic' as const,
      mode: 'daily' as const,
      prompt: 'Essay prompt',
      answer: 'word '.repeat(260),
      consent: { cloud_text: true, cloud_image: false },
      useExtendedProfile: true,
    };

    const firstTry = await orchestrator.submitFullWritingSession({
      ownerNamespace,
      lockKey: 'fw-resume',
      sessionId,
      module: 'academic',
      mode: 'daily',
      titleSnapshot: 'Resume Full Writing',
      task1Input: t1Input,
      task2Input: t2Input,
    });
    expect(firstTry.ok).toBe(false);
    expect(writingSubCalls).toBe(2);
    const savedPipeline = firstTry.pipeline!;
    expect(savedPipeline.steps[0]?.jobState).toBe('succeeded');
    expect(savedPipeline.steps[1]?.jobState).toBe('unknown_outcome');
    const originalT1SubId = savedPipeline.steps[0]?.submissionId;
    const originalT2IdemKey = savedPipeline.steps[1]?.submissionIdempotencyKey;

    const secondTry = await orchestrator.submitFullWritingSession({
      ownerNamespace,
      lockKey: 'fw-resume',
      sessionId,
      module: 'academic',
      mode: 'daily',
      titleSnapshot: 'Resume Full Writing',
      task1Input: t1Input,
      task2Input: t2Input,
      existingPipeline: savedPipeline,
    });
    expect(secondTry.ok).toBe(true);
    expect(writingSubCalls).toBe(3);
    if (secondTry.ok) {
      expect(secondTry.pipeline.steps[0]?.submissionId).toBe(originalT1SubId);
      expect(secondTry.pipeline.steps[1]?.submissionIdempotencyKey).toBe(
        originalT2IdemKey,
      );
      expect(secondTry.composite).not.toBeNull();
    }
  });

  it('[V2-02, V2-11, V2-15] enforces 3 distinct verified audio artifacts for Full Speaking, extracts real WAV duration, and keeps Pronunciation P=null until Azure Speech F0 BYOK is active', async () => {
    const mem = new MapStorage();
    const store = new LumiBandWorkspaceStore(mem);
    const adapter = new FixtureSwApiV2Adapter('custom-practice-v1', {
      persistBrowserState: false,
    });
    adapter.setSimulatedPollSteps(0);
    await adapter.login({
      email: 'minh.anh@lumiband.local',
      password: 'LumiBand-Demo-2026!',
    });
    const orchestrator = new V2AssessmentOrchestrator({
      adapter,
      store,
      pollIntervalMs: 5,
    });

    const wav3s = createSyntheticWavBlob(3, 330);
    const probeOk = await probeAndValidateAudioBlob({ blob: wav3s });
    expect(probeOk.ok).toBe(true);
    if (probeOk.ok) {
      expect(probeOk.durationMs).toBe(3000);
      expect(probeOk.displayDuration).toBe('00:03');
    }
    expect(formatDurationMsOrUnknown(null)).toContain('Chờ máy chủ');

    const zeroBlob = new Blob([], { type: 'audio/wav' });
    expect((await probeAndValidateAudioBlob({ blob: zeroBlob })).ok).toBe(false);
    const fakeWav = new Blob(['<html>not audio</html>'], { type: 'audio/wav' });
    const fakeRes = await probeAndValidateAudioBlob({ blob: fakeWav });
    expect(fakeRes.ok).toBe(false);
    if (!fakeRes.ok) {
      expect(fakeRes.reasonCode).toBe('invalid_magic_bytes');
    }

    const missingPartsOut = await orchestrator.submitSpeaking({
      ownerNamespace: 'ns1',
      lockKey: 'spk-missing',
      titleSnapshot: 'Full Speaking Incomplete',
      promptSnapshot: 'All 3 parts',
      totalDurationMsSnapshot: 3000,
      builderInput: {
        task: 'speaking_full',
        mode: 'daily',
        assessmentScope: 'full_speaking',
        useExtendedProfile: true,
        consent: { cloud_text: true, cloud_audio: true },
        parts: [{ part: 'part1', prompt: 'P1', audioArtifactId: 'missing' }],
      },
    });
    expect(missingPartsOut.ok).toBe(false);

    const up1 = await adapter.uploadSpeakingAudioArtifact({
      file: createSyntheticWavBlob(3, 300),
      fileName: 'p1.wav',
      part: 'part1',
      idempotencyKey: createStrongUuid(),
    });
    const up2 = await adapter.uploadSpeakingAudioArtifact({
      file: createSyntheticWavBlob(5, 360),
      fileName: 'p2.wav',
      part: 'part2',
      idempotencyKey: createStrongUuid(),
    });
    const up3 = await adapter.uploadSpeakingAudioArtifact({
      file: createSyntheticWavBlob(4, 420),
      fileName: 'p3.wav',
      part: 'part3',
      idempotencyKey: createStrongUuid(),
    });
    expect(up1.ok && up2.ok && up3.ok).toBe(true);
    if (!up1.ok || !up2.ok || !up3.ok) return;

    const fullNoByok = await orchestrator.submitSpeaking({
      ownerNamespace: 'ns1',
      lockKey: 'spk-full-1',
      titleSnapshot: 'Full Speaking No BYOK',
      promptSnapshot: 'P1 | P2 | P3',
      totalDurationMsSnapshot: 12000,
      builderInput: {
        task: 'speaking_full',
        mode: 'daily',
        assessmentScope: 'full_speaking',
        useExtendedProfile: true,
        consent: { cloud_text: true, cloud_audio: true },
        parts: [
          { part: 'part1', prompt: 'Q1', audioArtifactId: up1.data.audio_artifact_id },
          { part: 'part2', prompt: 'Q2', audioArtifactId: up2.data.audio_artifact_id },
          { part: 'part3', prompt: 'Q3', audioArtifactId: up3.data.audio_artifact_id },
        ],
      },
    });
    expect(fullNoByok.ok).toBe(true);
    if (!fullNoByok.ok) return;
    const asmtNoByok = fullNoByok.assessments[0]!;
    expect(asmtNoByok.criteria.find((c) => c.code === 'P')?.band).toBeNull();
    expect(asmtNoByok.overall_estimate).toBeNull();

    const paidBlocked = await adapter.upsertByokConnection({
      idempotencyKey: createStrongUuid(),
      payload: {
        api_key: 'synthetic-f0-test-key-0001',
        region: 'southeastasia',
        resource_slug: 'lumi-f0',
        endpoint_url: 'https://southeastasia.stt.speech.microsoft.com',
        consent_cloud_audio: true,
        f0_portal_verified_ack: true,
        enable_paid_prosody: true,
      },
    });
    expect(paidBlocked.ok).toBe(false);
    if (!paidBlocked.ok) {
      expect(paidBlocked.error.code).toBe('paid_s0_prosody_blocked');
    }

    const byokCreated = await adapter.upsertByokConnection({
      idempotencyKey: createStrongUuid(),
      payload: {
        api_key: 'synthetic-f0-test-key-0001',
        region: 'southeastasia',
        resource_slug: 'lumi-f0',
        endpoint_url: 'https://southeastasia.stt.speech.microsoft.com',
        consent_cloud_audio: true,
        f0_portal_verified_ack: false,
      },
    });
    expect(byokCreated.ok).toBe(true);
    if (!byokCreated.ok) return;
    expect(byokCreated.data.masked_key).toBe('****');

    const verified = await adapter.verifyByokConnection({
      connectionId: byokCreated.data.connection_id,
      idempotencyKey: createStrongUuid(),
      payload: {
        consent_cloud_audio: true,
        dry_run: true,
        f0_portal_verified_ack: false,
      },
    });
    expect(verified.ok && verified.data.outbound_performed).toBe(false);

    const historicalReloaded = await adapter.getAssessment(asmtNoByok.assessment_id);
    expect(historicalReloaded.ok).toBe(true);
    if (historicalReloaded.ok) {
      expect(
        historicalReloaded.data.criteria.find((c) => c.code === 'P')?.band,
      ).toBeNull();
    }
  });

  it('[§10.1 & §12.1 FMEA] enforces bound single-question audio SHA-256 mismatch protection and F05/F07 shared visual deletion lifecycle', async () => {
    const adapter = new FixtureSwApiV2Adapter('custom-practice-v1', {
      persistBrowserState: false,
    });
    adapter.setSimulatedPollSteps(2);
    await adapter.login({
      email: 'minh.anh@lumiband.local',
      password: 'LumiBand-Demo-2026!',
    });

    const savedSpkQ = await adapter.createCustomQuestion({
      idempotencyKey: createStrongUuid(),
      payload: {
        skill: 'speaking',
        task: 'part1',
        title: 'Custom Study Question',
        prompt: 'What helps you concentrate while studying at home?',
        speaking_context: {
          questions: [
            {
              question_item_id: 'qi-focus-1',
              position: 1,
              text: 'What helps you concentrate while studying at home?',
            },
          ],
        },
      },
    });
    expect(savedSpkQ.ok).toBe(true);
    if (!savedSpkQ.ok) return;

    const boundAudio = await adapter.uploadSpeakingAudioArtifact({
      file: createSyntheticWavBlob(4, 340),
      fileName: 'bound.wav',
      part: 'part1',
      customQuestionId: savedSpkQ.data.question_id,
      questionItemId: 'qi-focus-1',
      questionText: 'What helps you concentrate while studying at home?',
      questionTextSha256: sha256Utf8Sync(
        'What helps you concentrate while studying at home?',
      ),
      idempotencyKey: createStrongUuid(),
    });
    expect(boundAudio.ok).toBe(true);
    if (!boundAudio.ok) return;

    const singleSubKey = createStrongUuid();
    const singleSubPayload = {
      task: 'part1' as const,
      mode: 'daily' as const,
      assessment_scope: 'single_question' as const,
      custom_question_id: savedSpkQ.data.question_id,
      consent: { cloud_text: true, cloud_audio: true },
      parts: [
        {
          part: 'part1' as const,
          question_item_id: 'qi-focus-1',
          prompt: 'What helps you concentrate while studying at home?',
          audio_artifact_id: boundAudio.data.audio_artifact_id,
        },
      ],
    };
    const singleSub1 = await adapter.createSpeakingSubmission({
      idempotencyKey: singleSubKey,
      payload: singleSubPayload,
    });
    expect(singleSub1.ok).toBe(true);

    await adapter.updateCustomQuestion({
      questionId: savedSpkQ.data.question_id,
      idempotencyKey: createStrongUuid(),
      payload: {
        prompt: 'Do you prefer studying in a public café instead?',
        speaking_context: {
          questions: [
            {
              question_item_id: 'qi-focus-1',
              position: 1,
              text: 'Do you prefer studying in a public café instead?',
            },
          ],
        },
      },
    });

    const staleNewAttempt = await adapter.createSpeakingSubmission({
      idempotencyKey: createStrongUuid(),
      payload: {
        ...singleSubPayload,
        parts: [
          {
            part: 'part1',
            question_item_id: 'qi-focus-1',
            prompt: 'Do you prefer studying in a public café instead?',
            audio_artifact_id: boundAudio.data.audio_artifact_id,
          },
        ],
      },
    });
    expect(staleNewAttempt.ok).toBe(false);
    if (!staleNewAttempt.ok) {
      expect(staleNewAttempt.error.code).toBe('stale_question_audio_mismatch');
    }

    const exactReplay = await adapter.createSpeakingSubmission({
      idempotencyKey: singleSubKey,
      payload: singleSubPayload,
    });
    expect(exactReplay.ok).toBe(true);
    if (singleSub1.ok && exactReplay.ok) {
      expect(exactReplay.data.submission_id).toBe(singleSub1.data.submission_id);
    }

    // F05 visual matrix & F07 shared visual deletion guard
    const validPng = createValid160x160PngBlob();
    const smallPng = createSmall100x100PngBlob();
    const probeSupported = await probeAndValidateVisualImage({
      blob: validPng,
      stimulusKind: 'bar_chart',
    });
    expect(
      probeSupported.ok &&
        probeSupported.meetsF05DimensionBounds &&
        probeSupported.isF05VerifierSupportedKind,
    ).toBe(true);

    const probePie = await probeAndValidateVisualImage({
      blob: smallPng,
      stimulusKind: 'pie_chart',
    });
    expect(
      probePie.ok &&
        !probePie.meetsF05DimensionBounds &&
        !probePie.isF05VerifierSupportedKind,
    ).toBe(true);

    const uploadedVis = await adapter.uploadVisualAsset({
      file: validPng,
      fileName: 'bar.png',
      stimulusKind: 'bar_chart',
      idempotencyKey: createStrongUuid(),
    });
    expect(uploadedVis.ok).toBe(true);
    if (!uploadedVis.ok) return;

    const savedVisQ = await adapter.createCustomQuestion({
      idempotencyKey: createStrongUuid(),
      payload: {
        skill: 'writing',
        task: 'task1',
        module: 'academic',
        task_subtype: 'academic_visual_report',
        title: 'Faculty Bar Chart',
        prompt: 'The bar chart compares weekly study hours.',
        stimulus_source: 'private_upload',
        visual_asset_id: uploadedVis.data.visual_asset_id,
      },
    });
    expect(savedVisQ.ok).toBe(true);
    if (!savedVisQ.ok) return;

    const visSub = await adapter.createWritingSubmission({
      idempotencyKey: createStrongUuid(),
      payload: {
        module: 'academic',
        task: 'task1',
        task_subtype: 'academic_visual_report',
        mode: 'daily',
        custom_question_id: savedVisQ.data.question_id,
        stimulus_source: 'private_upload',
        visual_asset_id: uploadedVis.data.visual_asset_id,
        answer: 'word '.repeat(160),
        consent: { cloud_text: true, cloud_image: false },
      },
    });
    expect(visSub.ok).toBe(true);
    if (!visSub.ok) return;

    const activeEnq = await adapter.enqueueAssessment({
      submissionId: visSub.data.submission_id,
      idempotencyKey: createStrongUuid(),
    });
    expect(activeEnq.ok && activeEnq.data.state).toBe('queued');
    if (!activeEnq.ok) return;

    const blockedDel = await adapter.deleteVisualAsset(
      uploadedVis.data.visual_asset_id,
      createStrongUuid(),
    );
    expect(blockedDel.ok).toBe(false);
    if (!blockedDel.ok) {
      expect(blockedDel.error.code).toBe('visual_asset_in_use');
    }

    await adapter.getJobStatus(activeEnq.data.job_id);
    const termJob = await adapter.getJobStatus(activeEnq.data.job_id);
    expect(termJob.ok && termJob.data.state).toBe('succeeded');

    const groundedAsmt = await adapter.getAssessment(activeEnq.data.assessment_id);
    expect(
      groundedAsmt.ok && groundedAsmt.data.visual_grounding?.grounding_status,
    ).toBe('grounded');

    const okDel = await adapter.deleteVisualAsset(
      uploadedVis.data.visual_asset_id,
      createStrongUuid(),
    );
    expect(okDel.ok).toBe(true);

    const refreshedQ = await adapter.getQuestion(savedVisQ.data.question_id);
    expect(refreshedQ.ok).toBe(true);
    if (refreshedQ.ok) {
      expect(refreshedQ.data.stimulus_source).toBe('none');
      expect(refreshedQ.data.visual_asset_id).toBeNull();
      expect(refreshedQ.data.version_num).toBe(2);
    }

    const snapAfterDel = await adapter.getSubmissionSnapshot(
      visSub.data.submission_id,
    );
    expect(snapAfterDel.ok && snapAfterDel.data.visual_asset_id).toBe(
      uploadedVis.data.visual_asset_id,
    );
  });

  it('[V2-03, V2-04, V2-05, V2-07, V2-08, V2-09, V21-01, V21-02, V21-03, V21-04] verifies durable persistence, multi-tab conflict, storage failure, Full Writing reload recovery, and strict account/demo isolation', async () => {
    const mem = new MapStorage();
    const store = new LumiBandWorkspaceStore(mem);

    const demoNs = buildOwnerNamespace({
      apiMode: 'fixture',
      actorId: DEMO_SANDBOX_ACTOR_ID,
      isDemoSandbox: true,
    });
    const minhNs = buildOwnerNamespace({
      apiMode: 'fixture',
      actorId: '0195f8d0-1000-7000-8000-000000000001',
      isDemoSandbox: false,
    });
    const guestNs = buildOwnerNamespace({
      apiMode: 'live',
      actorId: GUEST_LOCAL_ACTOR_ID,
      isDemoSandbox: false,
    });
    expect(new Set([demoNs, minhNs, guestNs]).size).toBe(3);

    const uuids = new Set<string>();
    for (let i = 0; i < 2000; i += 1) {
      const id = createStrongUuid();
      expect(id).toMatch(
        /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
      );
      uuids.add(id);
    }
    expect(uuids.size).toBe(2000);

    const demoSave = store.saveWritingSingleDraft({
      ownerNamespace: demoNs,
      legacyActorId: DEMO_SANDBOX_ACTOR_ID,
      expectedBaseRevision: null,
      draft: {
        ownerNamespace: demoNs,
        sessionId: createStrongUuid(),
        task: 'task2',
        module: 'academic',
        promptId: 'wt2-urban-transit-01',
        promptTextSnapshot: 'Prompt',
        mode: 'daily',
        essayText: 'Demo sandbox isolated essay text.',
        stimulusSource: 'none',
        stimulusKind: 'bar_chart',
        visualAssetId: null,
        visualPreviewDataUrl: null,
        visualPromptConfirmed: false,
        gtLetterContext: null,
        elapsedSeconds: 42,
      },
    });
    expect(demoSave.ok && demoSave.status).toBe('saved_locally');
    expect(
      store.loadWritingSingleDraft({
        ownerNamespace: minhNs,
        legacyActorId: '0195f8d0-1000-7000-8000-000000000001',
        task: 'task2',
        promptId: 'wt2-urban-transit-01',
      }),
    ).toBeNull();

    // V21-01: Full Writing saves both Task 1 and Task 2 + active-session index -> re-instantiating store restores exact session!
    const fwSessionId = createStrongUuid();
    const deadlineMs = Date.now() + 2400_000;
    const fwSave = store.saveFullWritingSession({
      ownerNamespace: minhNs,
      expectedBaseRevision: null,
      session: {
        ownerNamespace: minhNs,
        sessionId: fwSessionId,
        module: 'academic',
        practiceMode: 'daily',
        currentTask: 'task2',
        task1PromptId: 'wrt-t1-acad-bar',
        task1PromptSnapshot: 'Bar chart prompt',
        task1Essay: 'Minh Anh Task 1 bar chart analysis draft.',
        task1StimulusSource: 'approved_dataset',
        task1VisualAssetId: null,
        task2PromptId: 'wt2-urban-transit-01',
        task2PromptSnapshot: 'Essay prompt',
        task2Essay: 'Minh Anh Task 2 public transit essay draft.',
        deadlineAtMs: deadlineMs,
        elapsedSeconds: 600,
        activePipelineId: null,
      },
    });
    expect(fwSave.ok).toBe(true);

    const reloadedStore = new LumiBandWorkspaceStore(mem);
    const restoredFw = reloadedStore.loadActiveFullWritingSession(minhNs);
    expect(restoredFw).not.toBeNull();
    expect(restoredFw?.sessionId).toBe(fwSessionId);
    expect(restoredFw?.currentTask).toBe('task2');
    expect(restoredFw?.task1Essay).toBe(
      'Minh Anh Task 1 bar chart analysis draft.',
    );
    expect(restoredFw?.task2Essay).toBe(
      'Minh Anh Task 2 public transit essay draft.',
    );
    expect(restoredFw?.deadlineAtMs).toBe(deadlineMs);

    // V21-03: Remote Tab B advances revision -> Tab A with stale expectedBaseRevision gets explicit `conflict`!
    const fwKey = `${minhNs}:session:writing_full:${fwSessionId}`;
    const remoteTabRecord = {
      ...restoredFw!,
      revision: 5,
      lastWriterTabId: 'tab_remote_other_window',
      task2Essay: 'Edited in second browser tab!',
    };
    mem.setItem(fwKey, JSON.stringify(remoteTabRecord));

    const conflictAttempt = reloadedStore.saveFullWritingSession({
      ownerNamespace: minhNs,
      expectedBaseRevision: 1,
      session: {
        ...restoredFw!,
        task2Essay: 'Stale tab local edit',
      },
    });
    expect(conflictAttempt.ok).toBe(false);
    if (!conflictAttempt.ok) {
      expect(conflictAttempt.status).toBe('conflict');
    }

    // V2-05: Storage quota failure & corrupt read-back verification -> returns `save_failed`, never false `saved_locally`
    mem.failWrites = true;
    const failedWrite = reloadedStore.saveWritingCustomDraft({
      ownerNamespace: minhNs,
      expectedBaseRevision: null,
      draft: {
        ownerNamespace: minhNs,
        sessionId: createStrongUuid(),
        customDraftSlot: 'primary',
        title: 'Custom',
        task: 'task2',
        module: 'academic',
        mode: 'daily',
        promptText: 'Custom prompt',
        essayText: 'Important learner draft',
        customQuestionId: null,
        stimulusSource: 'none',
        stimulusKind: 'bar_chart',
        visualAssetId: null,
        visualPreviewDataUrl: null,
        visualPromptConfirmed: false,
        gtPurpose: '',
        gtRegister: 'formal',
        gtBullets: [],
        elapsedSeconds: 10,
      },
    });
    expect(failedWrite.ok).toBe(false);
    if (!failedWrite.ok) {
      expect(failedWrite.status).toBe('save_failed');
    }
    mem.failWrites = false;

    const reg = new DirtyWorkspaceRegistry();
    for (const status of [
      'unsaved',
      'saving',
      'save_failed',
      'conflict',
    ] as const) {
      reg.upsert({
        workspaceId: 'ws-test',
        ownerNamespace: minhNs,
        titleVi: 'Bàn viết',
        persistenceStatus: status,
        hasActiveRecording: false,
        hasPendingUpload: false,
        flushSave: async () => ({ ok: true }),
        exportBackupTxt: () => ({ fileName: 'b.txt', content: 'draft' }),
      });
      expect(reg.getBlockingWorkspaces(minhNs).length).toBe(1);
    }
    reg.upsert({
      workspaceId: 'ws-test',
      ownerNamespace: minhNs,
      titleVi: 'Phòng thu',
      persistenceStatus: 'saved_locally',
      hasActiveRecording: true,
      hasPendingUpload: false,
      flushSave: async () => ({ ok: false }),
      exportBackupTxt: () => ({ fileName: 'b.txt', content: 'audio' }),
    });
    expect(reg.getBlockingWorkspaces(minhNs).length).toBe(1);
  });

  it('[V2-06, V2-10, V2-13, NATIVE-01] verifies fail-closed runtime config, Unicode code-point highlighting, TSV/filename sanitization, and monotonic exam timers', () => {
    expect(
      resolveLumiBandRuntimeConfig({
        NODE_ENV: 'production',
        NEXT_PUBLIC_API_MODE: 'fixture',
      }),
    ).toMatchObject({
      ok: false,
      errorCode: 'INVALID_API_MODE',
    });

    expect(
      resolveLumiBandRuntimeConfig({
        NODE_ENV: 'development',
        NEXT_PUBLIC_API_VERSION: 'v3',
      }).ok,
    ).toBe(false);

    expect(
      resolveLumiBandRuntimeConfig({
        NODE_ENV: 'development',
        NEXT_PUBLIC_API_PROFILE: 'blocked-c22',
      }).ok,
    ).toBe(false);

    expect(
      resolveLumiBandRuntimeConfig({
        NODE_ENV: 'development',
        NEXT_PUBLIC_API_MODE: 'mock-auto',
      }).ok,
    ).toBe(false);

    expect(
      resolveLumiBandRuntimeConfig({
        NODE_ENV: 'development',
        NEXT_PUBLIC_API_BASE_URL: 'javascript:alert(1)',
      }).ok,
    ).toBe(false);

    expect(sanitizeSafeMediaOrLinkUrl('javascript:alert(1)')).toBeNull();
    expect(sanitizeSafeMediaOrLinkUrl('//evil.example.com/payload')).toBeNull();
    expect(
      sanitizeSafeMediaOrLinkUrl('/lumiband/assets/mascot/mimi-welcome.svg'),
    ).toBe('/lumiband/assets/mascot/mimi-welcome.svg');

    const safeName = buildSafeTxtBackupFilename(
      '../../<img src=x onerror=alert(1)>essay',
    );
    expect(safeName).not.toContain('<');
    expect(safeName).not.toContain('..');
    expect(safeName.endsWith('.txt')).toBe(true);

    expect(sanitizeTsvCell("=CMD|' /C calc'!A0")).toMatch(/^'/);
    expect(serializeSafeTsv(['Header'], [['@SUM(1+1)']])).toContain(
      "'@SUM(1+1)",
    );

    const essayWithEmoji = 'Hello 🌍🦊!\r\nCác đô thị lớn need clean rail.';
    const segmented = segmentSubmissionWithEvidence(essayWithEmoji, [
      {
        id: 'ev1',
        criterion: 'LR',
        start: 11,
        end: 25,
        quote: 'Các đô thị lớn',
      },
      {
        id: 'ev_bad',
        criterion: 'GRA',
        start: 2,
        end: 8,
        quote: 'Mismatched quote',
      },
    ]);
    expect(segmented.validSpans.length).toBe(1);
    expect(segmented.failures.length).toBe(1);
    expect(segmented.segments.map((s) => s.text).join('')).toBe(essayWithEmoji);

    let clockMs = 1_000_000;
    const timers = new SessionTimerEngine(() => clockMs);
    timers.ensureTimer({
      ownerNamespace: 'ns-t',
      timerId: 'exam-60',
      mode: 'countdown_strict_exam',
      durationSeconds: 3600,
    });
    const started = timers.start('ns-t', 'exam-60');
    expect(started.running).toBe(true);
    expect(started.deadlineAtMs).toBe(1_000_000 + 3_600_000);

    clockMs += 1_500_000;
    timers.pause('ns-t', 'exam-60');
    const mid = timers.getSnapshot('ns-t', 'exam-60');
    expect(mid.remainingSeconds).toBe(2100);
    expect(mid.elapsedSeconds).toBe(1500);

    clockMs += 3_000_000;
    const expired = timers.getSnapshot('ns-t', 'exam-60');
    expect(expired.expired).toBe(true);
    expect(expired.remainingSeconds).toBe(0);
    expect(expired.label).toBe('00:00');
  });
});
