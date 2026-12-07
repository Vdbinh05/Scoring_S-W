/**
 * Tokenized microphone capture lifecycle controller for Speaking practice (FE-004).
 *
 * Guarantees:
 * - Every getUserMedia request is bound to a monotonic capture token.
 * - If route exit, unmount, cancel, delete, file replacement, or logout occurs BEFORE
 *   getUserMedia resolves, the late MediaStream's tracks are stopped immediately (.stop()),
 *   no MediaRecorder is instantiated, and no Blob / ObjectURL is created.
 * - Teardown detaches recorder listeners before stopping so stale onstop callbacks never run.
 * - Prior audio ObjectURLs are always revoked via URL.revokeObjectURL on replacement or teardown.
 * - Permission denial transitions cleanly to 'error' (leaving UI unstuck for retry or file upload).
 */

export type RecorderLifecycleState =
  | 'idle'
  | 'starting'
  | 'recording'
  | 'stopping'
  | 'recorded'
  | 'error';

export interface MediaTrackLike {
  readonly readyState: string;
  stop(): void;
}

export interface MediaStreamLike {
  getTracks(): MediaTrackLike[];
}

export interface FakeRecorderHandle {
  state: 'inactive' | 'recording' | 'paused';
  mimeType: string;
  ondataavailable: ((ev: { data: Blob }) => void) | null;
  onstop: (() => void) | null;
  start(timeslice?: number): void;
  stop(): void;
}

export interface SpeakingCaptureSnapshot {
  readonly recorderState: RecorderLifecycleState;
  readonly activeTrackCount: number;
  readonly audioBlob: Blob | null;
  readonly audioUrl: string | null;
  readonly audioSourceKind: 'mic' | 'upload' | null;
  readonly errorName: string | null;
}

export interface SpeakingCaptureControllerOptions {
  readonly requestAudioStream: () => Promise<MediaStreamLike>;
  readonly createRecorder: (stream: MediaStreamLike) => FakeRecorderHandle;
  readonly createObjectUrl?: (blob: Blob) => string;
  readonly revokeObjectUrl?: (url: string) => void;
  readonly onStateChange: (snapshot: SpeakingCaptureSnapshot) => void;
}

function stopStreamTracks(stream: MediaStreamLike | null): void {
  if (!stream) return;
  for (const track of stream.getTracks()) {
    try {
      track.stop();
    } catch {
      // ignore track stop errors
    }
  }
}

export class SpeakingCaptureController {
  private readonly requestAudioStream: () => Promise<MediaStreamLike>;
  private readonly createRecorder: (stream: MediaStreamLike) => FakeRecorderHandle;
  private readonly createObjectUrl: (blob: Blob) => string;
  private readonly revokeObjectUrl: (url: string) => void;
  private readonly onStateChange: (snapshot: SpeakingCaptureSnapshot) => void;

  private token = 0;
  private unmounted = false;
  private stream: MediaStreamLike | null = null;
  private recorder: FakeRecorderHandle | null = null;
  private chunks: Blob[] = [];

  private snapshot: SpeakingCaptureSnapshot = {
    recorderState: 'idle',
    activeTrackCount: 0,
    audioBlob: null,
    audioUrl: null,
    audioSourceKind: null,
    errorName: null,
  };

  constructor(options: SpeakingCaptureControllerOptions) {
    this.requestAudioStream = options.requestAudioStream;
    this.createRecorder = options.createRecorder;
    this.createObjectUrl =
      options.createObjectUrl ?? ((blob) => URL.createObjectURL(blob));
    this.revokeObjectUrl =
      options.revokeObjectUrl ?? ((url) => URL.revokeObjectURL(url));
    this.onStateChange = options.onStateChange;
  }

  getSnapshot(): SpeakingCaptureSnapshot {
    return this.snapshot;
  }

  mount(): void {
    this.unmounted = false;
  }

  private emit(next: Partial<SpeakingCaptureSnapshot>): void {
    this.snapshot = { ...this.snapshot, ...next };
    if (!this.unmounted) {
      this.onStateChange(this.snapshot);
    }
  }

  private releaseActiveStreamAndRecorder(): void {
    if (this.recorder) {
      const rec = this.recorder;
      this.recorder = null;
      rec.ondataavailable = null;
      rec.onstop = null;
      if (rec.state !== 'inactive') {
        try {
          rec.stop();
        } catch {
          // ignore
        }
      }
    }
    if (this.stream) {
      stopStreamTracks(this.stream);
      this.stream = null;
    }
    this.chunks = [];
  }

  private revokeActiveUrl(): void {
    if (this.snapshot.audioUrl) {
      const oldUrl = this.snapshot.audioUrl;
      try {
        this.revokeObjectUrl(oldUrl);
      } catch {
        // ignore
      }
      this.snapshot = {
        ...this.snapshot,
        audioBlob: null,
        audioUrl: null,
        audioSourceKind: null,
      };
    }
  }

  async start(): Promise<
    | { ok: true }
    | { ok: false; reason: 'cancelled' | 'empty_recording' | 'media_error'; errorName?: string }
  > {
    if (
      this.unmounted ||
      this.snapshot.recorderState === 'starting' ||
      this.snapshot.recorderState === 'recording'
    ) {
      return { ok: false, reason: 'cancelled' };
    }

    this.releaseActiveStreamAndRecorder();
    const myToken = ++this.token;
    this.emit({
      recorderState: 'starting',
      activeTrackCount: 0,
      errorName: null,
    });

    let acquiredStream: MediaStreamLike;
    try {
      acquiredStream = await this.requestAudioStream();
    } catch (err) {
      if (this.unmounted || myToken !== this.token) {
        return { ok: false, reason: 'cancelled' };
      }
      const errorName = err instanceof Error ? err.name || 'MicrophoneError' : 'MicrophoneError';
      this.releaseActiveStreamAndRecorder();
      this.emit({
        recorderState: 'error',
        activeTrackCount: 0,
        errorName,
      });
      return { ok: false, reason: 'media_error', errorName };
    }

    // CRITICAL FE-004 GUARD: If route exited, unmounted, cancelled, or logged out while permission prompt was open,
    // immediately stop every track on the late stream and exit without touching MediaRecorder or state!
    if (this.unmounted || myToken !== this.token) {
      stopStreamTracks(acquiredStream);
      return { ok: false, reason: 'cancelled' };
    }

    try {
      this.stream = acquiredStream;
      const liveTracks = acquiredStream
        .getTracks()
        .filter((t) => t.readyState === 'live').length;
      const recorder = this.createRecorder(acquiredStream);
      this.chunks = [];

      recorder.ondataavailable = (ev) => {
        if (this.unmounted || myToken !== this.token) return;
        if (ev.data && ev.data.size > 0) {
          this.chunks.push(ev.data);
        }
      };

      recorder.onstop = () => {
        if (this.unmounted || myToken !== this.token) {
          stopStreamTracks(acquiredStream);
          return;
        }
        const finalMime = recorder.mimeType || 'audio/webm';
        const merged = new Blob(this.chunks, { type: finalMime });
        this.releaseActiveStreamAndRecorder();

        if (merged.size === 0) {
          this.emit({
            recorderState: 'error',
            activeTrackCount: 0,
            errorName: 'EmptyRecordingError',
          });
          return;
        }

        this.revokeActiveUrl();
        const url = this.createObjectUrl(merged);
        this.emit({
          recorderState: 'recorded',
          activeTrackCount: 0,
          audioBlob: merged,
          audioUrl: url,
          audioSourceKind: 'mic',
          errorName: null,
        });
      };

      this.recorder = recorder;
      recorder.start(250);
      this.emit({
        recorderState: 'recording',
        activeTrackCount: liveTracks,
        errorName: null,
      });
      return { ok: true };
    } catch (err) {
      stopStreamTracks(acquiredStream);
      this.releaseActiveStreamAndRecorder();
      if (this.unmounted || myToken !== this.token) {
        return { ok: false, reason: 'cancelled' };
      }
      const errorName = err instanceof Error ? err.name || 'RecorderError' : 'RecorderError';
      this.emit({
        recorderState: 'error',
        activeTrackCount: 0,
        errorName,
      });
      return { ok: false, reason: 'media_error', errorName };
    }
  }

  stop(): void {
    if (this.unmounted || this.snapshot.recorderState !== 'recording' || !this.recorder) {
      return;
    }
    this.emit({ recorderState: 'stopping' });
    try {
      this.recorder.stop();
    } catch {
      this.token += 1;
      this.releaseActiveStreamAndRecorder();
      this.emit({ recorderState: 'idle', activeTrackCount: 0 });
    }
  }

  cancelStartingOrRecording(): void {
    this.token += 1;
    this.releaseActiveStreamAndRecorder();
    if (!this.unmounted) {
      this.emit({
        recorderState: this.snapshot.audioBlob ? 'recorded' : 'idle',
        activeTrackCount: 0,
        errorName: null,
      });
    }
  }

  replaceWithUploadedBlob(blob: Blob | null, markError = false): void {
    this.token += 1;
    this.releaseActiveStreamAndRecorder();
    this.revokeActiveUrl();
    if (!blob) {
      this.emit({
        recorderState: markError ? 'error' : 'idle',
        activeTrackCount: 0,
        audioBlob: null,
        audioUrl: null,
        audioSourceKind: null,
      });
      return;
    }
    const url = this.createObjectUrl(blob);
    this.emit({
      recorderState: 'recorded',
      activeTrackCount: 0,
      audioBlob: blob,
      audioUrl: url,
      audioSourceKind: 'upload',
      errorName: null,
    });
  }

  clearRecording(): void {
    this.token += 1;
    this.releaseActiveStreamAndRecorder();
    this.revokeActiveUrl();
    this.emit({
      recorderState: 'idle',
      activeTrackCount: 0,
      audioBlob: null,
      audioUrl: null,
      audioSourceKind: null,
      errorName: null,
    });
  }

  teardown(options?: { unmounting?: boolean }): void {
    this.token += 1;
    if (options?.unmounting) {
      this.unmounted = true;
    }
    this.releaseActiveStreamAndRecorder();
    this.revokeActiveUrl();
    this.snapshot = {
      recorderState: 'idle',
      activeTrackCount: 0,
      audioBlob: null,
      audioUrl: null,
      audioSourceKind: null,
      errorName: null,
    };
    if (!this.unmounted) {
      this.onStateChange(this.snapshot);
    }
  }
}
