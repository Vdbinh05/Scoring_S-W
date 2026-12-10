import { expect, it, vi } from 'vitest';
import { FixtureSwApiV2Adapter } from '@/services/v2-fixture-adapter';
import { V2AssessmentOrchestrator } from '@/services/v2-job-orchestrator';
import { LumiBandWorkspaceStore } from '@/services/workspace-store';

class TestStorage implements Storage {
  private data = new Map<string, string>();
  failWrite = false;
  corruptReadBack = false;
  get length() { return this.data.size; }
  clear() { this.data.clear(); }
  getItem(key: string) {
    const value = this.data.get(key);
    return value === undefined ? null : this.corruptReadBack ? '(' + value : value;
  }
  key(index: number) { return [...this.data.keys()][index] ?? null; }
  removeItem(key: string) { this.data.delete(key); }
  setItem(key: string, value: string) {
    if (this.failWrite) throw new DOMException('Test storage is full', 'QuotaExceededError');
    this.data.set(key, value);
  }
}

const request = {
  ownerNamespace: 'lumiband:v3:fixture:learner-test',
  lockKey: 'task2-test',
  titleSnapshot: 'Practice',
  promptSnapshot: 'Synthetic practice prompt',
  builderInput: {
    kind: 'task2',
    mode: 'daily',
    module: 'academic',
    prompt: 'Synthetic practice prompt',
    answer: 'Original synthetic answer about study habits.',
    consent: { cloud_text: true, cloud_image: false },
    useExtendedProfile: true,
  },
} as const;

async function setup(storage = new TestStorage()) {
  const adapter = new FixtureSwApiV2Adapter('custom-practice-v1', { persistBrowserState: false });
  const login = await adapter.login({ email: 'minh.anh@lumiband.local', password: 'LumiBand-Demo-2026!' });
  expect(login.ok).toBe(true);
  adapter.setSimulatedPollSteps(0);
  const send = adapter.createWritingSubmission.bind(adapter);
  const create = vi.spyOn(adapter, 'createWritingSubmission');
  const orchestrator = () => new V2AssessmentOrchestrator({
    adapter, store: new LumiBandWorkspaceStore(storage), pollIntervalMs: 1,
  });
  async function loseAcceptedResponse(params: Parameters<typeof adapter.createWritingSubmission>[0]) {
    const accepted = await send.call(adapter, params);
    expect(accepted.ok).toBe(true);
    return { ok: false, error: {
      category: 'network_timeout',
      userTitleVi: 'Hết thời gian chờ',
      userMessageVi: 'Chưa nhận được phản hồi',
      recoveryHintVi: 'Kiểm tra lại',
      retryable: true,
    } } as Awaited<ReturnType<typeof adapter.createWritingSubmission>>;
  }
  return { adapter, create, orchestrator, loseAcceptedResponse, send };
}

it('P1-01 blocks dispatch when the immutable submission cannot be saved', async () => {
  const storage = new TestStorage();
  storage.failWrite = true;
  const { create, orchestrator } = await setup(storage);
  const out = await orchestrator().submitSingleWriting(request);
  expect(out.ok).toBe(false);
  expect(create).not.toHaveBeenCalled();
});

it('P1-02 retries a lost accepted response with the same operation key after reload', async () => {
  const { adapter, create, orchestrator, loseAcceptedResponse } = await setup();
  create.mockImplementationOnce(loseAcceptedResponse);
  expect((await orchestrator().submitSingleWriting(request)).ok).toBe(false);
  expect((await orchestrator().submitSingleWriting(request)).ok).toBe(true);
  expect(create).toHaveBeenCalledTimes(2);
  expect(create.mock.calls[0][0].idempotencyKey).toBe(create.mock.calls[1][0].idempotencyKey);
  const submissions = await adapter.listSubmissions();
  expect(submissions.ok && submissions.data.items).toHaveLength(1);
});

it('P1-03 replays the original payload when the draft changed after an unknown result', async () => {
  const { create, orchestrator, loseAcceptedResponse } = await setup();
  create.mockImplementationOnce(loseAcceptedResponse);
  const first = await orchestrator().submitSingleWriting(request);
  expect(first.ok).toBe(false);
  const result = await orchestrator().submitSingleWriting({
    ...request,
    existingPipeline: first.pipeline,
    builderInput: { ...request.builderInput, answer: 'Revised synthetic answer.' },
  });
  expect(create).toHaveBeenCalledTimes(2);
  expect(JSON.stringify(create.mock.calls[1][0])).toBe(JSON.stringify(create.mock.calls[0][0]));
  expect(result.ok).toBe(true);
});

it('P1-01 reads back storage before any dispatch', async () => {
  const storage = new TestStorage();
  storage.corruptReadBack = true;
  const { create, orchestrator } = await setup(storage);
  expect((await orchestrator().submitSingleWriting(request)).ok).toBe(false);
  expect(create).not.toHaveBeenCalled();
});

it('P1-01 reports disabled storage without dispatch', async () => {
  const { adapter, create } = await setup();
  const orchestrator = new V2AssessmentOrchestrator({ adapter, store: new LumiBandWorkspaceStore() });
  expect((await orchestrator.submitSingleWriting(request)).ok).toBe(false);
  expect(create).not.toHaveBeenCalled();
});

it('P1-01 preserves the pre-dispatch record when writes fail after actual acceptance', async () => {
  const storage = new TestStorage();
  const { adapter, create, orchestrator, send } = await setup(storage);
  const enqueue = vi.spyOn(adapter, 'enqueueAssessment');
  create.mockImplementationOnce(async (params) => {
    const result = await send.call(adapter, params);
    expect(result.ok).toBe(true);
    storage.failWrite = true;
    return result;
  });
  expect((await orchestrator().submitSingleWriting(request)).ok).toBe(false);
  expect(enqueue).not.toHaveBeenCalled();
  const [pending] = new LumiBandWorkspaceStore(storage).listPipelines(request.ownerNamespace);
  expect(pending.steps[0].jobState).toBe('unknown_outcome');
  expect(pending.steps[0].submissionId).toBeNull();

  storage.failWrite = false;
  expect((await orchestrator().submitSingleWriting(request)).ok).toBe(true);
  expect(create.mock.calls[1][0]).toEqual(create.mock.calls[0][0]);
  expect(enqueue).toHaveBeenCalledTimes(1);
  const submissions = await adapter.listSubmissions();
  expect(submissions.ok && submissions.data.items).toHaveLength(1);
});

it('P1-01 keeps 65 unresolved pipelines without evicting the oldest', async () => {
  const storage = new TestStorage();
  const { create, orchestrator, loseAcceptedResponse } = await setup(storage);
  for (let i = 0; i < 65; i++) {
    create.mockImplementationOnce(loseAcceptedResponse);
    const result = await orchestrator().submitSingleWriting({ ...request, lockKey: 'scope-' + i });
    expect(result.ok).toBe(false);
  }
  const records = new LumiBandWorkspaceStore(storage).listPipelines(request.ownerNamespace);
  expect(records).toHaveLength(65);
  expect(records.find((record) => record.intent?.scope === 'scope-0')?.steps[0].jobState).toBe('unknown_outcome');
});

it('P1-03 stops replay when the persisted immutable snapshot is corrupted', async () => {
  const storage = new TestStorage();
  const { create, orchestrator, loseAcceptedResponse } = await setup(storage);
  create.mockImplementationOnce(loseAcceptedResponse);
  expect((await orchestrator().submitSingleWriting(request)).ok).toBe(false);
  const key = storage.key(0)!;
  const changed = JSON.parse(storage.getItem(key)!);
  changed.intent.requests[0].payload.answer = 'Changed synthetic answer.';
  storage.setItem(key, JSON.stringify(changed));
  expect((await orchestrator().submitSingleWriting(request)).ok).toBe(false);
  expect(create).toHaveBeenCalledTimes(1);
});

it('P1-02 serializes clicks on the same owner and workspace without blocking another workspace', async () => {
  const { create, orchestrator, send } = await setup();
  let release!: () => void;
  const held = new Promise<void>((resolve) => { release = resolve; });
  create.mockImplementationOnce(async (params) => {
    await held;
    return send.call(undefined, params);
  });
  const first = orchestrator().submitSingleWriting(request);
  const duplicate = await orchestrator().submitSingleWriting(request);
  expect(duplicate.ok).toBe(false);
  const other = await orchestrator().submitSingleWriting({ ...request, lockKey: 'different-question' });
  expect(other.ok).toBe(true);
  release();
  expect((await first).ok).toBe(true);
  expect(create).toHaveBeenCalledTimes(2);
});

it('P1-03 denies an explicit retry from a different owner namespace', async () => {
  const { create, orchestrator, loseAcceptedResponse } = await setup();
  create.mockImplementationOnce(loseAcceptedResponse);
  const first = await orchestrator().submitSingleWriting(request);
  expect(first.pipeline).not.toBeNull();
  const wrongOwner = await orchestrator().resumePersistedPipeline({
    pipeline: first.pipeline!,
    ownerNamespace: 'lumiband:v3:fixture:different-user',
  });
  expect(wrongOwner.ok).toBe(false);
  expect(create).toHaveBeenCalledTimes(1);
});

it('P1-02 replays enqueue after its accepted response is lost without another submission', async () => {
  const { adapter, create, orchestrator } = await setup();
  const send = adapter.enqueueAssessment.bind(adapter);
  const enqueue = vi.spyOn(adapter, 'enqueueAssessment').mockImplementationOnce(async (params) => {
    const accepted = await send(params);
    expect(accepted.ok).toBe(true);
    return { ok: false, error: { category: 'network_timeout', code: 'network_timeout' } } as Awaited<ReturnType<typeof send>>;
  });
  expect((await orchestrator().submitSingleWriting(request)).ok).toBe(false);
  expect((await orchestrator().submitSingleWriting(request)).ok).toBe(true);
  expect(create).toHaveBeenCalledTimes(1);
  expect(enqueue).toHaveBeenCalledTimes(2);
  expect(enqueue.mock.calls[1][0]).toEqual(enqueue.mock.calls[0][0]);
});

it('P1-02 preserves both individual results and replays the same composite request', async () => {
  const { adapter, create, orchestrator } = await setup();
  const send = adapter.createWritingComposite.bind(adapter);
  const composite = vi.spyOn(adapter, 'createWritingComposite').mockImplementationOnce(async (params) => {
    const accepted = await send(params);
    expect(accepted.ok).toBe(true);
    return { ok: false, error: { category: 'network_timeout', code: 'network_timeout' } } as Awaited<ReturnType<typeof send>>;
  });
  const full = {
    ownerNamespace: request.ownerNamespace,
    lockKey: 'full-test-composite',
    titleSnapshot: 'Full writing',
    sessionId: 'e3531152-be67-4bd2-a1c5-1ff2e43b3d80',
    module: 'academic',
    mode: 'daily',
    task1Input: {
      kind: 'academic_task1',
      mode: 'daily',
      prompt: 'Synthetic bar chart',
      answer: 'word '.repeat(165),
      stimulusSource: 'approved_dataset',
      approvedStimulusId: 'stim-1',
      consent: { cloud_text: true, cloud_image: false },
      useExtendedProfile: true,
    },
    task2Input: { ...request.builderInput, answer: 'word '.repeat(260) },
  } as const;
  const first = await orchestrator().submitFullWritingSession(full);
  expect(first.ok).toBe(false);
  if (first.ok) throw new Error('Composite response should have been lost');
  expect(first.partialAssessments).toHaveLength(2);
  expect(first.pipeline?.terminalResultIds).toHaveLength(0);
  const recovered = await orchestrator().resumePersistedPipeline({
    ownerNamespace: request.ownerNamespace,
    pipeline: first.pipeline!,
  });
  expect(recovered.ok && recovered.composite).toBeTruthy();
  expect(create).toHaveBeenCalledTimes(2);
  expect(composite).toHaveBeenCalledTimes(2);
  expect(composite.mock.calls[1][0]).toEqual(composite.mock.calls[0][0]);
});

it('P1-02 does not replay operation keys against a different API version', async () => {
  const { adapter, create, orchestrator, loseAcceptedResponse } = await setup();
  create.mockImplementationOnce(loseAcceptedResponse);
  expect((await orchestrator().submitSingleWriting(request)).ok).toBe(false);
  vi.spyOn(adapter as import('@/services/sw-api-v2-client').SwApiV2Adapter, 'getContractVersion').mockReturnValue('v1');
  expect((await orchestrator().submitSingleWriting(request)).ok).toBe(false);
  expect(create).toHaveBeenCalledTimes(1);
});

it('FE24F explains terminal quota exhaustion without automatically dispatching another job', async () => {
  const { adapter, orchestrator, create } = await setup();
  adapter.setSimulatedPollSteps(1);
  const getStatus = adapter.getJobStatus.bind(adapter);
  vi.spyOn(adapter, 'getJobStatus').mockImplementation(async (...params) => {
    const result = await getStatus(...params);
    if (!result.ok) return result;
    return { ...result, data: { ...result.data, state: 'failed', reason_code: 'quota_exhausted' } };
  });
  const enqueue = vi.spyOn(adapter, 'enqueueAssessment');
  const retry = vi.spyOn(adapter, 'retryJob');
  const outcome = await orchestrator().submitSingleWriting(request);
  expect(outcome).toMatchObject({ ok: false, userTitleVi: 'Đã hết hạn mức chấm hiện tại' });
  if (outcome.ok) throw new Error('Quota exhaustion must not create a result');
  expect(outcome.recoveryHintVi).toContain('khi hạn mức khả dụng');
  expect(outcome.pipeline?.steps[0]).toMatchObject({ jobState: 'failed', reasonCode: 'quota_exhausted' });
  expect(create).toHaveBeenCalledTimes(1);
  expect(enqueue).toHaveBeenCalledTimes(1);
  expect(retry).not.toHaveBeenCalled();
});
