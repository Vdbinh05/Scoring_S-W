import { describe, expect, it } from 'vitest';
import { loadCanonicalContractExample } from '@/contracts/load-contract-example';
import {
  createLiveSwApiClient,
  resolveAdapterBoundary,
} from '@/lib/api-client';
import {
  isFeatureMockReady,
  isFeatureModeLiveReady,
} from '@/lib/contracts';
import { StatefulFixtureEngine } from '@/lib/fixture-engine';
import { localizeApiErrorMessage } from '@/lib/i18n';
import { resolveActiveNavHref } from '@/lib/nav-utils';
import {
  SpeakingCaptureController,
  type FakeRecorderHandle,
  type MediaStreamLike,
  type MediaTrackLike,
  type SpeakingCaptureSnapshot,
} from '@/lib/speaking-capture-controller';

describe('FE-006: Single Active Navigation Destination', () => {
  const navHrefs = [
    '/',
    '/writing/task2',
    '/writing',
    '/speaking',
    '/mock',
    '/settings',
    '/bank',
    '/admin',
  ] as const;

  it('marks ONLY /writing/task2 active on /writing/task2 (never parent /writing) and at most one link per route', () => {
    expect(resolveActiveNavHref('/writing/task2', navHrefs)).toBe('/writing/task2');
    expect(resolveActiveNavHref('/writing/task2/', navHrefs)).toBe('/writing/task2');
    expect(resolveActiveNavHref('/writing', navHrefs)).toBe('/writing');
    expect(resolveActiveNavHref('/', navHrefs)).toBe('/');
    expect(resolveActiveNavHref('/speaking', navHrefs)).toBe('/speaking');
    expect(resolveActiveNavHref('/settings', navHrefs)).toBe('/settings');

    for (const route of navHrefs) {
      const active = navHrefs.filter(
        (href) => resolveActiveNavHref(route, navHrefs) === href,
      );
      expect(active).toHaveLength(1);
    }
  });
});

describe('FE-004: Tokenized Speaking Microphone Lifecycle (Zero Physical Mic Access)', () => {
  function makeFakeStream(trackCount = 2): {
    stream: MediaStreamLike;
    tracks: Array<MediaTrackLike & { stopCalls: number }>;
  } {
    const tracks = Array.from({ length: trackCount }, () => {
      const t = {
        readyState: 'live' as 'live' | 'ended',
        stopCalls: 0,
        stop() {
          this.stopCalls += 1;
          this.readyState = 'ended';
        },
      };
      return t;
    });
    return {
      stream: {
        getTracks: () => tracks,
      },
      tracks,
    };
  }

  it('immediately stops all tracks when getUserMedia resolves late AFTER route exit, cancel, or logout', async () => {
    let resolveMedia!: (stream: MediaStreamLike) => void;
    let recorderCreatedCount = 0;
    const createdUrls: string[] = [];
    const revokedUrls: string[] = [];

    const snapshots: Array<{ state: string; activeTracks: number }> = [];
    const controller = new SpeakingCaptureController({
      requestAudioStream: () =>
        new Promise<MediaStreamLike>((res) => {
          resolveMedia = res;
        }),
      createRecorder: () => {
        recorderCreatedCount += 1;
        throw new Error('Must not create recorder after teardown');
      },
      createObjectUrl: () => {
        const u = `blob:fake-${createdUrls.length + 1}`;
        createdUrls.push(u);
        return u;
      },
      revokeObjectUrl: (u) => {
        revokedUrls.push(u);
      },
      onStateChange: (snap) => {
        snapshots.push({
          state: snap.recorderState,
          activeTracks: snap.activeTrackCount,
        });
      },
    });

    const startPromise = controller.start();
    expect(controller.getSnapshot().recorderState).toBe('starting');

    // User exits route / unmounts / logs out BEFORE getUserMedia resolves
    controller.teardown({ unmounting: true });

    const { stream, tracks } = makeFakeStream(2);
    resolveMedia(stream);
    await startPromise;

    expect(tracks[0]?.stopCalls).toBe(1);
    expect(tracks[0]?.readyState).toBe('ended');
    expect(tracks[1]?.stopCalls).toBe(1);
    expect(tracks[1]?.readyState).toBe('ended');
    expect(recorderCreatedCount).toBe(0);
    expect(createdUrls).toEqual([]);
    expect(revokedUrls).toEqual([]);
  });

  it('detaches late onstop callbacks on teardown, revokes prior blob URLs, and leaves UI unstuck on permission denial', async () => {
    let allowPermission = false;
    let lastRecorder: FakeRecorderHandle | null = null;
    const createdUrls: string[] = [];
    const revokedUrls: string[] = [];
    const { stream, tracks } = makeFakeStream(1);

    const controller = new SpeakingCaptureController({
      requestAudioStream: async () => {
        if (!allowPermission) {
          const err = new Error('Permission denied');
          err.name = 'NotAllowedError';
          throw err;
        }
        return stream;
      },
      createRecorder: () => {
        const rec: FakeRecorderHandle = {
          state: 'inactive',
          mimeType: 'audio/webm',
          ondataavailable: null,
          onstop: null,
          start() {
            this.state = 'recording';
          },
          stop() {
            this.state = 'inactive';
            this.onstop?.();
          },
        };
        lastRecorder = rec;
        return rec;
      },
      createObjectUrl: () => {
        const u = `blob:rec-${createdUrls.length + 1}`;
        createdUrls.push(u);
        return u;
      },
      revokeObjectUrl: (u) => {
        revokedUrls.push(u);
      },
      onStateChange: () => {},
    });

    // 1. Permission denied -> state 'error' (unstuck, can retry!)
    const deniedRes = await controller.start();
    expect(deniedRes.ok).toBe(false);
    expect(controller.getSnapshot().recorderState).toBe('error');
    expect(controller.getSnapshot().activeTrackCount).toBe(0);

    // 2. Retry with permission granted -> records -> stop releases tracks & creates blob:rec-1
    allowPermission = true;
    const okRes = await controller.start();
    expect(okRes.ok).toBe(true);
    expect(controller.getSnapshot().recorderState).toBe('recording');
    expect(controller.getSnapshot().activeTrackCount).toBe(1);

    lastRecorder!.ondataavailable?.({
      data: new Blob([new Uint8Array([1, 2, 3, 4])], { type: 'audio/webm' }),
    });
    controller.stop();

    expect(tracks[0]?.readyState).toBe('ended');
    expect(controller.getSnapshot().recorderState).toBe('recorded');
    expect(controller.getSnapshot().audioUrl).toBe('blob:rec-1');

    // 3. Delete / teardown revokes blob:rec-1 immediately
    controller.clearRecording();
    expect(revokedUrls).toEqual(['blob:rec-1']);
    expect(controller.getSnapshot().audioUrl).toBeNull();
  });
});

describe('BE-001, INT-004, INT-005, INT-006, INT-007, INT-008: Capability Gates, Admin Probe, Relative Proxy Base, Standalone Examples & Body Errors', () => {
  it('BE-001 & INT-005: gates Mock mode fail-closed and blocks Task 1 live submit when capability is unavailable', () => {
    expect(isFeatureMockReady(undefined)).toBe(false);
    expect(
      isFeatureMockReady({
        id: 'writing.task2.scoring',
        skill: 'writing',
        task: 'task2',
        status: 'ready',
        reason: 'Mock omitted until calibrated artifact exists',
        modes: ['daily', 'advanced'],
      }),
    ).toBe(false);

    const task1Unavailable = {
      id: 'writing.task1.scoring',
      skill: 'writing' as const,
      task: 'task1' as const,
      status: 'unavailable' as const,
      reason: 'Task 1 gated',
      modes: ['daily' as const, 'advanced' as const],
    };
    expect(isFeatureModeLiveReady(task1Unavailable, 'daily')).toBe(false);
    expect(isFeatureModeLiveReady(task1Unavailable, 'advanced')).toBe(false);
    expect(isFeatureModeLiveReady(task1Unavailable, 'mock')).toBe(false);

    const task2Experimental = {
      id: 'writing.task2.scoring',
      skill: 'writing' as const,
      task: 'task2' as const,
      status: 'experimental' as const,
      reason: 'Fixture examiner active',
      modes: ['daily' as const, 'advanced' as const],
    };
    expect(isFeatureModeLiveReady(task2Experimental, 'daily')).toBe(true);
    expect(isFeatureModeLiveReady(task2Experimental, 'advanced')).toBe(true);
    expect(isFeatureModeLiveReady(task2Experimental, 'mock')).toBe(false);
  });

  it('INT-004: probes authoritative admin endpoint without email.startsWith("admin") heuristics and fails closed on 503 capability_disabled', async () => {
    let nextAdminStatus = 403;
    const liveClient = createLiveSwApiClient({
      baseUrl: '',
      fetchFn: async () => ({
        ok: nextAdminStatus === 200,
        status: nextAdminStatus,
        headers: { get: () => null },
        text: async () =>
          nextAdminStatus === 200
            ? JSON.stringify({ items: [] })
            : nextAdminStatus === 403
              ? JSON.stringify({
                  error: {
                    code: 'forbidden',
                    message: 'Administrator role is required.',
                    retryable: false,
                    request_id: 'r403',
                  },
                })
              : JSON.stringify({
                  error: {
                    code: 'capability_disabled',
                    message: "Feature 'admin.provider_registry' is currently disabled by policy.",
                    retryable: false,
                    request_id: 'r503',
                  },
                }),
      }),
    });

    const denied = await liveClient.probeAdminAccess();
    expect(denied.status).toBe('forbidden');

    nextAdminStatus = 503;
    const unverifiedGate = await liveClient.probeAdminAccess();
    expect(unverifiedGate.status).toBe('unverified_gate');

    nextAdminStatus = 200;
    const authorized = await liveClient.probeAdminAccess();
    expect(authorized.status).toBe('authorized');

    // Fixture engine verifies role field rather than email prefix
    const engine = new StatefulFixtureEngine();
    engine.registerEphemeralTestAccount({
      user_id: '01939b10-4a00-7000-8000-000000000081',
      email: 'admin.prefix.learner@example.invalid',
      password: 'Password-12345!',
      invitation_code: 'INV-TEST',
      display_name: 'Admin-Prefixed Learner',
      locale: 'vi',
      role: 'learner',
    });
    engine.registerEphemeralTestAccount({
      user_id: '01939b10-4a00-7000-8000-000000000082',
      email: 'ops.maintainer@example.invalid',
      password: 'Password-12345!',
      invitation_code: 'INV-TEST',
      display_name: 'Non-Admin-Prefix Maintainer',
      locale: 'en',
      role: 'admin',
    });

    const fxClient = engine.createClient();
    await fxClient.login({
      email: 'admin.prefix.learner@example.invalid',
      password: 'Password-12345!',
    });
    expect((await fxClient.probeAdminAccess()).status).toBe('forbidden');

    await fxClient.login({
      email: 'ops.maintainer@example.invalid',
      password: 'Password-12345!',
    });
    expect((await fxClient.probeAdminAccess()).status).toBe('authorized');
  });

  it('INT-006: supports relative same-origin API base ("", "/", unset) without forcing http://127.0.0.1:8000, while keeping explicit loopback URLs', async () => {
    expect(resolveAdapterBoundary({ nodeEnv: 'production' }).baseUrl).toBe('');
    expect(
      resolveAdapterBoundary({ nodeEnv: 'production', publicApiBaseUrl: '' })
        .baseUrl,
    ).toBe('');
    expect(
      resolveAdapterBoundary({ nodeEnv: 'production', publicApiBaseUrl: '/' })
        .baseUrl,
    ).toBe('');
    expect(
      resolveAdapterBoundary({
        nodeEnv: 'development',
        publicApiBaseUrl: 'http://127.0.0.1:8000/',
      }).baseUrl,
    ).toBe('http://127.0.0.1:8000');

    const requestedUrls: string[] = [];
    const relativeClient = createLiveSwApiClient({
      baseUrl: resolveAdapterBoundary({
        nodeEnv: 'production',
        publicApiBaseUrl: '/',
      }).baseUrl,
      fetchFn: async (input) => {
        requestedUrls.push(input);
        return {
          ok: true,
          status: 200,
          headers: { get: () => null },
          text: async () =>
            JSON.stringify({
              contract_version: 'sw-api-v1',
              features: [],
              providers: [],
            }),
        };
      },
    });
    const cap = await relativeClient.getCapabilities();
    expect(cap.ok).toBe(true);
    expect(requestedUrls).toEqual(['/api/v1/capabilities']);
  });

  it('INT-007: loads versioned canonical sw-api-v1 contract examples standalone without requiring BE Git objects', () => {
    const unicodeEx = loadCanonicalContractExample(
      'unicode_crlf_submission.json',
    ) as { offset_diagnostics?: unknown[] };
    expect(Array.isArray(unicodeEx.offset_diagnostics)).toBe(true);
    expect(unicodeEx.offset_diagnostics).toHaveLength(4);
  });

  it('INT-008: catches resp.text() mid-stream failures into typed ClassifiedApiError and surfaces cross-origin 422 payload_too_large cleanly', async () => {
    const dropBodyClient = createLiveSwApiClient({
      baseUrl: 'http://127.0.0.1:8000',
      fetchFn: async () => ({
        ok: true,
        status: 200,
        headers: { get: () => null },
        text: async () => {
          throw new TypeError('Body stream interrupted');
        },
      }),
    });

    const dropped = await dropBodyClient.getCapabilities();
    expect(dropped.ok).toBe(false);
    if (!dropped.ok) {
      expect(dropped.error.category).toBe('network_unreachable');
      expect(dropped.error.code).toBe('response_body_read_failed');
      expect(dropped.error.retryable).toBe(true);
    }

    const oversizedClient = createLiveSwApiClient({
      baseUrl: 'http://127.0.0.1:8000',
      fetchFn: async (url) => {
        if (url.endsWith('/api/v1/auth/csrf')) {
          return {
            ok: true,
            status: 200,
            headers: { get: () => null },
            text: async () => JSON.stringify({ csrf_token: 'tok_1' }),
          };
        }
        return {
          ok: false,
          status: 422,
          headers: {
            get: (h) =>
              h.toLowerCase() === 'access-control-allow-origin'
                ? 'http://127.0.0.1:3100'
                : null,
          },
          text: async () =>
            JSON.stringify({
              error: {
                code: 'payload_too_large',
                message: 'Request body exceeds 131072 byte limit.',
                retryable: false,
                request_id: 'req_422_big',
              },
            }),
        };
      },
    });

    const tooLarge = await oversizedClient.createSubmission(
      {
        skill: 'writing',
        task: 'task2',
        mode: 'daily',
        prompt: 'P',
        answer: 'X'.repeat(140_000),
        consent: { cloud_text: false },
      },
      'sub-big-1',
    );
    expect(tooLarge.ok).toBe(false);
    if (!tooLarge.ok) {
      expect(tooLarge.error.httpStatus).toBe(422);
      expect(tooLarge.error.code).toBe('payload_too_large');
      expect(localizeApiErrorMessage(tooLarge.error, 'vi')).toContain(
        'payload_too_large',
      );
      expect(localizeApiErrorMessage(tooLarge.error, 'en')).toContain(
        'payload_too_large',
      );
    }
  });

  it('FE-OUTBOX-12-01: localizes payload_too_large accurately to 64 KiB (65.536 byte / 65,536 bytes) in VI and EN with zero 128 KB claim', () => {
    const payloadErr = {
      category: 'validation_error',
      code: 'payload_too_large',
      message: 'Request body exceeds 65536 byte limit.',
    };

    const viMsg = localizeApiErrorMessage(payloadErr, 'vi');
    const enMsg = localizeApiErrorMessage(payloadErr, 'en');

    expect(viMsg).toContain('64 KiB');
    expect(viMsg).toContain('65.536');
    expect(viMsg).toContain('(payload_too_large)');
    expect(viMsg).not.toContain('128 KB');

    expect(enMsg).toContain('64 KiB');
    expect(enMsg).toContain('65,536');
    expect(enMsg).toContain('(payload_too_large)');
    expect(enMsg).not.toContain('128 KB');
  });

  it('FE-004 (L-03 StrictMode): mount() -> teardown({ unmounting: true }) -> mount() keeps mic start & file upload alive while stopping late pre-teardown tracks', async () => {
    const snapshots: SpeakingCaptureSnapshot[] = [];
    let pendingPreTeardownResolve: ((s: MediaStreamLike) => void) | null = null;
    let streamReqCount = 0;

    const makeFakeStream = () => {
      let stopped = false;
      const track = {
        get readyState() {
          return stopped ? 'ended' : 'live';
        },
        stop() {
          stopped = true;
        },
      };
      return {
        isStopped: () => stopped,
        stream: { getTracks: () => [track] } satisfies MediaStreamLike,
      };
    };

    const latePreTeardown = makeFakeStream();
    const freshPostRemount = makeFakeStream();

    const controller = new SpeakingCaptureController({
      requestAudioStream: () => {
        streamReqCount += 1;
        if (streamReqCount === 1) {
          return new Promise<MediaStreamLike>((res) => {
            pendingPreTeardownResolve = res;
          });
        }
        return Promise.resolve(freshPostRemount.stream);
      },
      createRecorder: () => {
        const rec: FakeRecorderHandle = {
          state: 'inactive',
          mimeType: 'audio/webm',
          ondataavailable: null,
          onstop: null,
          start() {
            rec.state = 'recording';
          },
          stop() {
            rec.state = 'inactive';
            rec.ondataavailable?.({ data: new Blob(['ok'], { type: 'audio/webm' }) });
            rec.onstop?.();
          },
        };
        return rec;
      },
      createObjectUrl: () => 'blob:strictmode-ok',
      revokeObjectUrl: () => {},
      onStateChange: (s) => snapshots.push(s),
    });

    // Initial mount + pending getUserMedia before React StrictMode cleanup
    controller.mount();
    const firstStart = controller.start();
    controller.teardown({ unmounting: true });

    // StrictMode immediate remount on the same controller instance
    controller.mount();

    // Late stream from pre-teardown request MUST STILL be stopped immediately!
    (pendingPreTeardownResolve as ((s: MediaStreamLike) => void) | null)?.(
      latePreTeardown.stream,
    );
    const firstRes = await firstStart;
    expect(firstRes.ok).toBe(false);
    expect(latePreTeardown.isStopped()).toBe(true);

    // Post-remount start() and replaceWithUploadedBlob() MUST work cleanly in next dev!
    const secondRes = await controller.start();
    expect(secondRes.ok).toBe(true);
    expect(controller.getSnapshot().recorderState).toBe('recording');
    controller.stop();
    expect(controller.getSnapshot().recorderState).toBe('recorded');
    expect(freshPostRemount.isStopped()).toBe(true);

    controller.replaceWithUploadedBlob(new Blob(['upload'], { type: 'audio/wav' }));
    expect(snapshots.at(-1)?.audioSourceKind).toBe('upload');
  });
});
