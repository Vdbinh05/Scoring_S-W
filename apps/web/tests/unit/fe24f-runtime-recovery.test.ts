import { afterEach, describe, expect, it, vi } from 'vitest';
import { resolveLumiBandRuntimeConfig } from '@/domain/env-config';
import type { CustomPracticeAssessmentHistoryItemV2 } from '@/contracts/v2/sw-api-v2.types';
import { uploadWritingVisual } from '@/services/durable-upload';
import { eligibleProgress } from '@/services/progress-history';
import { createStrongUuid, sha256BytesSync, sha256Utf8Sync } from '@/services/security-utils';
import { LiveSwApiV2Client, type SwApiV2Adapter } from '@/services/sw-api-v2-client';

describe('FE24F V2-only runtime', () => {
  it('fails closed for V1 configuration and rejects direct V1 transport construction', () => {
    expect(resolveLumiBandRuntimeConfig({ NEXT_PUBLIC_API_VERSION: 'v1' })).toMatchObject({
      ok: false, errorCode: 'INVALID_API_VERSION',
    });
    expect(() => new LiveSwApiV2Client({ apiVersion: 'v1', baseUrl: '', initialProfile: 'legacy-c21' }))
      .toThrow(/requires API V2/);
  });

  it('requires the V2 profile in production and test builds explicitly opt into fixtures', () => {
    expect(resolveLumiBandRuntimeConfig({ NODE_ENV: 'production', NEXT_PUBLIC_API_PROFILE: 'legacy-c21' }))
      .toMatchObject({ ok: false, errorCode: 'INVALID_API_PROFILE' });
    expect(resolveLumiBandRuntimeConfig({ NODE_ENV: 'production', NEXT_PUBLIC_API_MODE: 'fixture', NEXT_PUBLIC_ENABLE_FIXTURE_E2E: '1' }))
      .toMatchObject({ ok: true, apiVersion: 'v2', apiMode: 'fixture' });
  });
});

describe('FE24F durable upload identity', () => {
  const owner = 'lumiband:v3:live:user-a';
  const picture = { file: new Blob(['synthetic image bytes'], { type: 'image/png' }), fileName: 'study.png', stimulusKind: 'bar_chart' as const };
  const ok = (id: string) => ({ ok: true, status: 201, data: { visual_asset_id: id } });
  const failure = (category: string, httpStatus?: number) => ({ ok: false, error: { category, httpStatus } });

  function setup() {
    const values = new Map<string, string>();
    const receipts = new Map<string, string>();
    let epoch = 1;
    const send = vi.fn(async (body: { idempotencyKey: string }): Promise<unknown> => {
      const id = receipts.get(body.idempotencyKey) ?? 'asset-' + (receipts.size + 1);
      receipts.set(body.idempotencyKey, id);
      return ok(id);
    });
    const read = vi.fn(async (id: string): Promise<unknown> => ok(id));
    const adapter = { getAuthEpoch: () => epoch, uploadVisualAsset: send, getVisualAsset: read } as unknown as SwApiV2Adapter;
    vi.stubGlobal('window', { isSecureContext: true, localStorage: {
      getItem: (key: string) => values.get(key) ?? null,
      setItem: (key: string, value: string) => values.set(key, value),
      removeItem: (key: string) => values.delete(key),
    }});
    vi.stubGlobal('navigator', { locks: { request: (_key: string, _opts: unknown, run: (lock: unknown) => unknown) => run({}) } });
    const upload = (scope: string, options: { file?: Blob; replaceArtifactId?: string; owner?: string } = {}) =>
      uploadWritingVisual(adapter, options.owner ?? owner, { scope, replaceArtifactId: options.replaceArtifactId },
        { ...picture, file: options.file ?? picture.file });
    return { values, receipts, send, read, upload, switchOwner: () => ++epoch };
  }

  afterEach(() => vi.unstubAllGlobals());

  it('replays one pending upload after an accepted response is lost and verifies the result', async () => {
    const { receipts, send, read, upload } = setup();
    send.mockImplementationOnce(async (request) => {
      receipts.set(request.idempotencyKey, 'first-accepted-asset');
      return failure('network_timeout');
    });
    await expect(upload('draft-a')).resolves.toMatchObject({ ok: false, error: { code: 'upload_outcome_unknown' } });
    await expect(upload('draft-a')).resolves.toMatchObject({ ok: true, data: { visual_asset_id: 'first-accepted-asset' } });
    await upload('draft-a');
    expect(send).toHaveBeenCalledTimes(2);
    expect( read.mock.calls.map(([id]) => id)).toEqual(['first-accepted-asset', 'first-accepted-asset']);
    expect(send.mock.calls[0][0].idempotencyKey).toBe(send.mock.calls[1][0].idempotencyKey);
    expect(receipts.size).toBe(1);
  });

  it('uses separate keys for an intentional replacement, a different session and another owner', async () => {
    const { receipts, upload, values } = setup();
    await upload('draft-a');
    await upload('draft-a', { replaceArtifactId: 'asset-1' });
    await upload('draft-b');
    await upload('draft-b', { owner: 'lumiband:v3:live:user-b' });
    expect(receipts.size).toBe(4);
    expect(values.size).toBe(3);
  });

  it('does not repost an artifact that the server has deleted', async () => {
    const { send, read, upload } = setup();
    await upload('draft-a');
    read.mockResolvedValueOnce(failure('not_found', 404));
    await expect(upload('draft-a')).resolves.toMatchObject({ ok: false, error: { code: 'artifact_missing' } });
    expect(send).toHaveBeenCalledTimes(1);
  });

  it('stops before transport if storage or browser locks are unavailable', async () => {
    const { send, upload } = setup();
    vi.stubGlobal('navigator', {});
    await expect(upload('draft-a')).resolves.toMatchObject({ ok: false, error: { code: 'upload_lock_unavailable' } });
    expect(send).not.toHaveBeenCalled();
  });

  it('migrates a FE-24 receipt exactly once across two intentionally different scopes', async () => {
    const { values, send, upload } = setup();
    const { file, ...metadata } = picture;
    const fp = sha256Utf8Sync(JSON.stringify({
      file: sha256BytesSync(new Uint8Array(await file.arrayBuffer())), type: file.type, metadata,
    }));
    const oldKey = owner + ':upload:v1:visual:' + fp;
    const legacy = createStrongUuid();
    values.set(oldKey, legacy);
    await expect(upload('draft-a')).resolves.toMatchObject({ ok: true });
    await expect(upload('draft-b')).resolves.toMatchObject({ ok: true });
    expect(send.mock.calls[0][0].idempotencyKey).toBe(legacy);
    expect(send.mock.calls[1][0].idempotencyKey).not.toBe(legacy);
    expect(values.has(oldKey)).toBe(false);
  });

  it('does not materialize a delayed accepted upload under a changed auth epoch', async () => {
    const { receipts, send, upload, switchOwner, values } = setup();
    send.mockImplementationOnce(async (request) => {
      receipts.set(request.idempotencyKey, 'old-owner');
      switchOwner();
      return ok('old-owner');
    });
    await expect(upload('draft-a')).resolves.toMatchObject({ ok: false, error: { code: 'stale_session' } });
    expect([...values.values()].map((item) => JSON.parse(item).artifactId)).toEqual([null]);
  });
});

it('FE24F progress excludes null, incomplete, failed, single question, fixture, and duplicate scores', () => {
  const original: CustomPracticeAssessmentHistoryItemV2 = {
    assessment_id: 'original', submission_id: 's-1', skill: 'speaking', task: 'speaking_full', mode: 'daily',
    job_state: 'succeeded', quality: 'provisional', overall_estimate: 6.5, created_at: '2026-12-01T00:00:00Z',
  };
  const later = { ...original, assessment_id: 'later', created_at: '2026-12-03T00:00:00Z', mode: 'advanced' as const };
  const other = { ...original, assessment_id: 'other', submission_id: 's-2' };
  const items: CustomPracticeAssessmentHistoryItemV2[] = [
    original,
    { ...original, submission_id: 'null', overall_estimate: null },
    { ...original, submission_id: 'incomplete', quality: 'incomplete' },
    { ...original, submission_id: 'failed', job_state: 'failed' },
    { ...original, submission_id: 'single', assessment_scope: 'single_question' },
    { ...original, submission_id: 'writing', skill: 'writing' },
    other, later,
  ];
  expect(eligibleProgress(items, 'speaking', true).map((item) => item.assessment_id)).toEqual(['later', 'other']);
  expect(eligibleProgress(items, 'speaking', false)).toEqual([]);
});
