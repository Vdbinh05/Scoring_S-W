'use client';

import { SECURE_OPERATION_MESSAGE_VI, withOperationLock } from '@/services/operation-lock';
import { eligibleProgress } from '@/services/progress-history';
import { PendingSubmissionList } from '@/components/lumiband/PendingSubmissionList';
import { uploadSpeakingAudio } from '@/services/durable-upload';
import { useRouter, useSearchParams } from 'next/navigation';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  GuardedLink,
  useLumiBand,
} from '@/components/lumiband/LumiBandProvider';
import { LumiIcon } from '@/components/lumiband/LumiIcons';
import { MimiMascot } from '@/components/lumiband/MimiMascot';
import { WorkbenchShell } from '@/components/lumiband/WorkbenchShell';
import type {
  AudioEvidenceV2,
  ByokConnectionV2Response,
  CustomPracticeAssessmentHistoryItemV2,
  CustomPracticeAssessmentV2Response,
  CustomPracticeQuestionBankItemV2,
  SpeakingPart,
} from '@/contracts/v2/sw-api-v2.types';
import {
  type CatalogSpeakingItem,
  findSpeakingCatalogById,
  LUMIBAND_SPEAKING_CATALOG,
} from '@/domain/catalog-data';
import {
  createSyntheticWavBlob,
  formatDurationMsOrUnknown,
  probeAndValidateAudioBlob,
} from '@/services/media-and-timers';
import { createStrongUuid, sha256Utf8Sync } from '@/services/security-utils';
import {
  buildSafeTxtBackupFilename,
  type FullSpeakingSessionRecord,
  type PersistenceSaveStatus,
  type SpeakingPartClipMeta,
} from '@/services/workspace-store';

function pickSupportedRecorderMime(): string {
  if (
    typeof window === 'undefined' ||
    typeof MediaRecorder === 'undefined' ||
    typeof MediaRecorder.isTypeSupported !== 'function'
  ) {
    return '';
  }
  const candidates = [
    'audio/webm;codecs=opus',
    'audio/webm',
    'audio/ogg;codecs=opus',
    'audio/mp4',
  ];
  for (const mime of candidates) {
    if (MediaRecorder.isTypeSupported(mime)) return mime;
  }
  return '';
}

function localizeSpeakingLimitationVi(lim: {
  code: string;
  message: string;
  message_vi?: string | null;
}): string {
  if (lim.code === 'single_task_scope_only') {
    return 'Phản hồi chỉ áp dụng cho bài nói này. Kết quả không phải điểm IELTS Overall bốn kỹ năng.';
  }
  if (lim.code === 'single_question_speaking_practice_only') {
    return 'Chế độ luyện một câu ngắn chỉ phản hồi chi tiết từng tiêu chí để bạn sửa diễn đạt, không cấp điểm Band tổng Speaking.';
  }
  if (
    lim.code.includes('pronunciation') ||
    lim.code.includes('pa_') ||
    lim.code.includes('byok')
  ) {
    return 'Tiêu chí Phát âm (P) được giữ Chưa chấm do lượt nộp này chưa có kết quả phân tích âm học Azure Speech F0.';
  }
  if (lim.code === 'synthetic_demo_attempt') {
    return 'Kết quả mô phỏng cục bộ (Chế độ Demo), tách biệt khỏi thống kê học viên thật.';
  }
  return lim.message_vi?.trim() || lim.message;
}

/* ==========================================================================
   1. Speaking Overview (/speaking bare; forwards /speaking?topic=... to Practice)
   ========================================================================== */

export function SpeakingOverviewOrLegacyPracticeRoute() {
  const searchParams = useSearchParams();
  if (
    searchParams.has('topic') ||
    searchParams.has('prompt') ||
    searchParams.has('promptId')
  ) {
    return <SpeakingPracticeView />;
  }
  return <SpeakingDashboardView />;
}

export function SpeakingDashboardView() {
  const { adapter, authState, targetBand, openIllustrativeSample } =
    useLumiBand();
  const [historyItems, setHistoryItems] = useState<
    ReadonlyArray<CustomPracticeAssessmentHistoryItemV2>
  >([]);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const res = await adapter.listAssessments({
        skill: 'speaking',
        limit: 20,
      });
      if (!cancelled && res.ok) setHistoryItems(res.data.items);
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [adapter]);

  const isDemo =
    authState === 'demo_sandbox' || adapter.adapterKind === 'fixture';
  const latestRealScored = eligibleProgress(historyItems, 'speaking', !isDemo)[0];

  return (
    <WorkbenchShell studio="speaking">
      <div className="stack-lg view-enter">
        <section className="studio-portal portal-speaking">
          <div className="stack-md">
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <span className="badge badge-speaking">
                <LumiIcon name="mic" size="sm" />
                <span>SPEAKING STUDIO</span>
              </span>
              <span className="badge badge-neutral">
                Part 1 · Part 2 Cue Card · Part 3 · Đề tự tạo
              </span>
            </div>

            <h1>Phòng Thu Phản Xạ Nói &amp; Phân Tích Phát Âm</h1>
            <p style={{ color: 'var(--ink-secondary)' }}>
              Giao diện tập trung trọn vẹn vào câu hỏi hiện tại, đồng hồ chuẩn
              bị dàn ý, sóng âm trực quan và phản hồi bám sát từng lượt nói.
            </p>

            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
              <GuardedLink
                href="/speaking/practice"
                className="btn btn-speaking"
              >
                <LumiIcon name="mic" size="sm" />
                <span>Vào phòng thu luyện nói</span>
              </GuardedLink>
              <GuardedLink
                href="/speaking/custom"
                className="btn btn-secondary"
              >
                + Tự tạo câu hỏi Nói mới
              </GuardedLink>
              <GuardedLink href="/speaking/mock" className="btn btn-ghost">
                <LumiIcon name="clock" size="sm" />
                <span>Luyện đủ 3 Parts</span>
              </GuardedLink>
            </div>
          </div>

          <div className="card">
            <div className="flex-between">
              <div>
                <span className="field-hint">
                  Điểm Speaking gần nhất (Bài xác thực)
                </span>
                <div
                  className="mono"
                  style={{
                    fontSize: '2.05rem',
                    fontWeight: 800,
                    color: 'var(--speaking-ink)',
                  }}
                >
                  {latestRealScored &&
                  latestRealScored.overall_estimate !== null
                    ? latestRealScored.overall_estimate.toFixed(1)
                    : 'Chưa có'}{' '}
                  <small
                    style={{ fontSize: '0.86rem', color: 'var(--ink-muted)' }}
                  >
                    / Mục tiêu {targetBand.toFixed(1)}
                  </small>
                </div>
              </div>
              <MimiMascot pose="speaking" size="md" />
            </div>

            <p className="field-hint" style={{ marginTop: 8 }}>
              {historyItems.length === 0
                ? 'Chưa có lượt nộp Speaking nào của tài khoản này. Bạn có thể thu bài mới hoặc xem báo cáo mẫu bên dưới.'
                : `Đã lưu ${historyItems.length} lượt nộp Speaking trong Nhật ký tài khoản.`}
            </p>

            <div
              className="flex-between"
              style={{
                marginTop: 12,
                paddingTop: 10,
                borderTop: '1px solid var(--border-subtle)',
                fontSize: '0.84rem',
              }}
            >
              <GuardedLink href="/speaking/history">
                Nhật ký bài đã nói ({historyItems.length})
              </GuardedLink>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => openIllustrativeSample('speaking')}
              >
                Xem báo cáo mẫu minh họa
              </button>
            </div>
          </div>
        </section>

        <div className="flex-between">
          <h2>Chủ đề luyện nói chọn lọc</h2>
          <GuardedLink
            href="/speaking/topics"
            className="btn btn-secondary btn-sm"
          >
            <span>Duyệt toàn bộ kho chủ đề</span>
            <LumiIcon name="arrowRight" size="sm" />
          </GuardedLink>
        </div>

        <div className="grid-3">
          {LUMIBAND_SPEAKING_CATALOG.slice(0, 3).map((topic) => (
            <div key={topic.id} className="card card-interactive stack-md">
              <div className="flex-between">
                <span className="badge badge-speaking">{topic.partLabel}</span>
                <span className="badge badge-brand">{topic.forecastTag}</span>
              </div>
              <h3>{topic.title}</h3>
              <p className="field-hint">
                {topic.category} · Dải mục tiêu {topic.targetBandRange}
              </p>
              <GuardedLink
                href={`/speaking/practice?topic=${encodeURIComponent(topic.id)}`}
                className="btn btn-speaking btn-sm"
                style={{ marginTop: 'auto' }}
              >
                <LumiIcon name="mic" size="sm" />
                <span>Vào phòng thu chủ đề này</span>
              </GuardedLink>
            </div>
          ))}
        </div>
      </div>
    </WorkbenchShell>
  );
}

/* ==========================================================================
   2. Speaking Topics Catalog (/speaking/topics)
   ========================================================================== */

export function SpeakingTopicsView() {
  const [partFilter, setPartFilter] = useState<string>('ALL');
  const [searchQuery, setSearchQuery] = useState('');

  const filtered = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return LUMIBAND_SPEAKING_CATALOG.filter((t) => {
      if (partFilter !== 'ALL' && t.partLabel !== partFilter) return false;
      if (
        q &&
        !t.title.toLowerCase().includes(q) &&
        !t.category.toLowerCase().includes(q) &&
        !t.prompt.toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [partFilter, searchQuery]);

  return (
    <WorkbenchShell studio="speaking">
      <div className="stack-lg view-enter">
        <div className="flex-between">
          <div className="stack-xs">
            <h1>Kho Chủ Đề IELTS Speaking (Parts 1-3)</h1>
            <p style={{ color: 'var(--ink-secondary)' }}>
              Chọn một bộ đề biên soạn sẵn hoặc tự tạo câu hỏi cá nhân trong Kho
              đề.
            </p>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <GuardedLink href="/speaking/custom" className="btn btn-secondary">
              + Tự tạo đề Nói
            </GuardedLink>
            <GuardedLink href="/speaking/practice" className="btn btn-speaking">
              <span>Vào phòng thu</span>
              <LumiIcon name="arrowRight" size="sm" />
            </GuardedLink>
          </div>
        </div>

        <div className="card flex-between">
          <div className="chip-row">
            {['ALL', 'Part 1', 'Part 2', 'Part 3'].map((p) => (
              <button
                key={p}
                type="button"
                className={`chip${partFilter === p ? ' is-active' : ''}`}
                aria-pressed={partFilter === p}
                onClick={() => setPartFilter(p)}
              >
                {p === 'ALL' ? 'Tất cả các phần' : p}
              </button>
            ))}
          </div>

          <div style={{ minWidth: 220, flex: 1, maxWidth: 340 }}>
            <label htmlFor="speaking-topic-search" className="sr-only">
              Tìm chủ đề Speaking
            </label>
            <input
              id="speaking-topic-search"
              className="input"
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Tìm chủ đề (Quiet place, Routine, Transport)..."
            />
          </div>
        </div>

        {filtered.length === 0 ? (
          <div className="card mimi-companion">
            <MimiMascot pose="empty" size="lg" />
            <div className="mimi-companion-body stack-xs">
              <strong>Không tìm thấy chủ đề khớp bộ lọc</strong>
              <p className="field-hint">
                Hãy đặt lại bộ lọc hoặc tự tạo câu hỏi mới cho riêng bạn nhé.
              </p>
            </div>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => {
                setPartFilter('ALL');
                setSearchQuery('');
              }}
            >
              Đặt lại bộ lọc
            </button>
          </div>
        ) : (
          <div className="grid-3">
            {filtered.map((t) => (
              <div key={t.id} className="card card-interactive stack-md">
                <div className="flex-between">
                  <span className="badge badge-speaking">
                    {t.partLabel} · {t.category}
                  </span>
                </div>
                <h3>{t.title}</h3>
                <p
                  style={{
                    fontSize: '0.86rem',
                    color: 'var(--ink-secondary)',
                  }}
                >
                  {t.questions[0]?.text ?? t.prompt}
                </p>
                <div
                  className="flex-between"
                  style={{
                    marginTop: 'auto',
                    paddingTop: 8,
                    borderTop: '1px solid var(--border-subtle)',
                  }}
                >
                  <span className="field-hint">
                    {t.questions.length} câu hỏi
                  </span>
                  <GuardedLink
                    href={`/speaking/practice?topic=${encodeURIComponent(t.id)}`}
                    className="btn btn-speaking btn-sm"
                  >
                    <LumiIcon name="mic" size="sm" />
                    <span>Luyện nói</span>
                  </GuardedLink>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </WorkbenchShell>
  );
}

/* ==========================================================================
   Shared Audio Booth Hook (Real Browser MediaRecorder + File Upload + Fixture WAV)
   ========================================================================== */

interface CapturedAudioState {
  readonly blob: Blob;
  readonly localBlobId: string;
  readonly objectUrl: string;
  readonly mediaType: string;
  readonly byteLength: number;
  readonly sha256: string;
  readonly durationMs: number | null;
  readonly displayDuration: string;
  readonly paShortEligible: boolean;
  readonly sourceKind: 'microphone_live' | 'file_upload' | 'synthetic_fixture';
  readonly boundQuestionSha256: string;
  readonly boundPrompt: string;
  readonly boundPart: SpeakingPart | null;
  readonly durable: boolean;
}

function useAudioCaptureBooth(params: {
  ownerNamespace: string;
  currentPromptForBinding: string;
  currentPartForBinding?: SpeakingPart;
  recoveryScope?: string;
}) {
  const { audioRepo, timerEngine } = useLumiBand();
  const [lifecycle, setLifecycle] = useState<
    | 'idle'
    | 'requesting_permission'
    | 'recording'
    | 'processing'
    | 'recorded'
    | 'error'
  >('idle');
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [captured, setCaptured] = useState<CapturedAudioState | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);

  const streamRef = useRef<MediaStream | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const generation = useRef(0);
  const capturing = useRef(false);
  const objectUrlRef = useRef<string | null>(null);
  const audioPlayerRef = useRef<HTMLAudioElement | null>(null);

  const recoveryKey = params.recoveryScope
    ? params.ownerNamespace + ':audio-recovery:' + sha256Utf8Sync(params.recoveryScope) : null;
  const boundQuestionSha256 = sha256Utf8Sync(params.currentPromptForBinding);
  const recTimerId = 'speaking_booth_stopwatch';
  const [recTimerSnap, setRecTimerSnap] = useState(() =>
    timerEngine.ensureTimer({
      ownerNamespace: params.ownerNamespace,
      timerId: recTimerId,
      mode: 'stopwatch',
      durationSeconds: 180,
    }),
  );

  useEffect(() => {
    const iv = setInterval(() => {
      setRecTimerSnap(
        timerEngine.getSnapshot(params.ownerNamespace, recTimerId),
      );
    }, 300);
    return () => clearInterval(iv);
  }, [timerEngine, params.ownerNamespace]);

  const discardMedia = useCallback(() => {
    generation.current++;
    capturing.current = false;
    const player = audioPlayerRef.current;
    audioPlayerRef.current = null;
    if (player) {
      player.onended = null;
      player.onerror = null;
      player.pause();
      player.src = '';
    }
    const recorder = recorderRef.current;
    recorderRef.current = null;
    if (recorder) {
      recorder.onstop = null;
      recorder.ondataavailable = null;
      recorder.onerror = null;
      if (recorder.state !== 'inactive') recorder.stop();
    }
    const stream = streamRef.current;
    streamRef.current = null;
    for (const track of stream?.getTracks() ?? []) {
      track.onended = null;
      track.stop();
    }
    if (objectUrlRef.current) URL.revokeObjectURL(objectUrlRef.current);
    objectUrlRef.current = null;
  }, []);

  useEffect(() => () => {
    discardMedia();
    timerEngine.pause(params.ownerNamespace, recTimerId);
  }, [discardMedia, params.ownerNamespace, timerEngine]);

  useEffect(() => {
    if (!recoveryKey) return;
    discardMedia();
    setCaptured(null);
    setIsPlaying(false);
    setLifecycle('idle');
    setErrorMsg(null);
    const token = generation.current;
    async function restore() {
      try {
        const raw = localStorage.getItem(recoveryKey!);
        if (!raw) return;
        const saved = JSON.parse(raw) as { id?: string; question?: string; source?: CapturedAudioState['sourceKind'] };
        if (!saved.id || saved.question !== boundQuestionSha256
          || !saved.source || !['microphone_live', 'file_upload', 'synthetic_fixture'].includes(saved.source)) return;
        const record = await audioRepo.getBlob(params.ownerNamespace, saved.id);
        if (generation.current !== token) return;
        if (!record) {
          setErrorMsg('Không tìm thấy bản thu đã lưu hoặc tệp đã hỏng. Hãy chọn tệp gốc hoặc thu lại.');
          return;
        }
        const objectUrl = URL.createObjectURL(record.blob);
        objectUrlRef.current = objectUrl;
        setCaptured({
          blob: record.blob, localBlobId: saved.id, objectUrl, sourceKind: saved.source,
          mediaType: record.mediaType, byteLength: record.blob.size, sha256: record.sha256,
          durationMs: record.durationMs, displayDuration: formatDurationMsOrUnknown(record.durationMs),
          paShortEligible: record.durationMs !== null && record.durationMs <= 30_000,
          boundPrompt: params.currentPromptForBinding, boundQuestionSha256,
          boundPart: null, durable: true,
        });
        setLifecycle('recorded');
      } catch {
        if (generation.current === token) setErrorMsg('Không thể đọc thông tin bản thu trên thiết bị.');
      }
    }
    void restore();
    return discardMedia;
  }, [audioRepo, discardMedia, recoveryKey, boundQuestionSha256, params.ownerNamespace, params.currentPromptForBinding]);

  const ingestAudioBlob = useCallback(async (
    blob: Blob,
    sourceKind: CapturedAudioState['sourceKind'],
    fallbackElapsedMs?: number,
  ) => {
    discardMedia();
    const token = generation.current;
    setIsPlaying(false);
    setCaptured(null);
    setLifecycle('processing');
    setErrorMsg(null);
    const probed = await probeAndValidateAudioBlob({ blob, recordedDurationFallbackMs: fallbackElapsedMs ?? null });
    if (generation.current !== token) return;
    if (!probed.ok) {
      setLifecycle('error');
      setErrorMsg(probed.messageVi);
      return;
    }
    const localBlobId = createStrongUuid();
    const saved = await audioRepo.putBlob({
      ownerNamespace: params.ownerNamespace,
      blobId: localBlobId,
      blob,
      mediaType: probed.mediaType,
      sha256: probed.sha256,
      durationMs: probed.durationMs,
    });
    if (generation.current !== token) {
      if (saved.durable) void audioRepo.deleteBlob(params.ownerNamespace, localBlobId);
      return;
    }
    let durable = saved.durable;
    if (durable && recoveryKey) {
      try {
        const previous = localStorage.getItem(recoveryKey);
        const pointer = JSON.stringify({ id: localBlobId, question: boundQuestionSha256, source: sourceKind });
        localStorage.setItem(recoveryKey, pointer);
        durable = localStorage.getItem(recoveryKey) === pointer;
        if (durable && previous) {
          const { id } = JSON.parse(previous) as { id?: string };
          if (id && id !== localBlobId) void audioRepo.deleteBlob(params.ownerNamespace, id);
        }
      } catch {
        durable = false;
      }
    }
    const objectUrl = URL.createObjectURL(blob);
    objectUrlRef.current = objectUrl;
    setCaptured({
      blob, localBlobId, objectUrl, sourceKind,
      mediaType: probed.mediaType,
      byteLength: probed.byteLength,
      sha256: probed.sha256,
      durationMs: probed.durationMs,
      displayDuration: probed.displayDuration,
      paShortEligible: probed.paShortAudioEligible,
      boundPrompt: params.currentPromptForBinding,
      boundQuestionSha256,
      boundPart: params.currentPartForBinding ?? null,
      durable,
    });
    if (!durable) {
      setErrorMsg('Bản thu chỉ còn trên trang này. Hãy tải bản sao trước khi rời trang.');
    }
    setLifecycle('recorded');
  }, [audioRepo, discardMedia, params.ownerNamespace, params.currentPromptForBinding, params.currentPartForBinding, recoveryKey, boundQuestionSha256]);

  const startLiveMicRecording = async () => {
    if (capturing.current) return;
    setErrorMsg(null);
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setLifecycle('error');
      setErrorMsg('Trình duyệt chưa hỗ trợ thu âm trực tiếp. Bạn có thể chọn tệp âm thanh có sẵn.');
      return;
    }

    discardMedia();
    setCaptured(null);
    setIsPlaying(false);
    const token = generation.current;
    capturing.current = true;
    setLifecycle('requesting_permission');
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (generation.current !== token) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      streamRef.current = stream;
      const chunks: BlobPart[] = [];
      const mime = pickSupportedRecorderMime();
      const recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
      const startedAt = Date.now();
      recorderRef.current = recorder;
      timerEngine.reset(params.ownerNamespace, recTimerId, 180);
      timerEngine.start(params.ownerNamespace, recTimerId);

      for (const track of stream.getAudioTracks()) {
        track.onended = () => {
          if (generation.current === token && recorder.state === 'recording') recorder.stop();
        };
      }
      recorder.ondataavailable = (event) => {
        if (generation.current === token && event.data.size > 0) chunks.push(event.data);
      };
      recorder.onerror = () => {
        if (generation.current !== token) return;
        discardMedia();
        timerEngine.pause(params.ownerNamespace, recTimerId);
        setLifecycle('error');
        setErrorMsg('Luồng thu âm bị gián đoạn. Vui lòng thu lại.');
      };
      recorder.onstop = () => {
        if (generation.current !== token) return;
        timerEngine.pause(params.ownerNamespace, recTimerId);
        // This callback retains the Part and prompt from the render that started the recording.
        void ingestAudioBlob(new Blob(chunks, { type: recorder.mimeType || 'audio/webm' }),
          'microphone_live', Math.max(0, Date.now() - startedAt));
      };
      recorder.start(250);
      setLifecycle('recording');
    } catch {
      if (generation.current !== token) return;
      discardMedia();
      timerEngine.pause(params.ownerNamespace, recTimerId);
      setLifecycle('error');
      setErrorMsg('Không thể mở micro. Hãy kiểm tra quyền truy cập hoặc chọn tệp âm thanh.');
    }
  };

  const stopLiveMicRecording = () => {
    if (recorderRef.current && recorderRef.current.state === 'recording') {
      recorderRef.current.stop();
    }
  };

  const generateDemoWavClip = async (durationSec = 4) => {
    const wavBlob = createSyntheticWavBlob(durationSec, 340);
    await ingestAudioBlob(wavBlob, 'synthetic_fixture', durationSec * 1000);
  };

  const clearCaptured = useCallback(() => {
    if (recoveryKey && captured?.localBlobId) {
      try {
        const pointer = JSON.parse(localStorage.getItem(recoveryKey) ?? 'null') as { id?: string } | null;
        if (pointer?.id === captured.localBlobId) {
          localStorage.removeItem(recoveryKey);
          void audioRepo.deleteBlob(params.ownerNamespace, captured.localBlobId);
        }
      } catch {
        // An unreadable pointer is left for device-data cleanup.
      }
    }
    discardMedia();
    timerEngine.pause(params.ownerNamespace, recTimerId);
    setCaptured(null);
    setIsPlaying(false);
    setLifecycle('idle');
    setErrorMsg(null);
  }, [discardMedia, timerEngine, params.ownerNamespace, audioRepo, captured?.localBlobId, recoveryKey]);

  const togglePlayback = () => {
    if (!captured?.objectUrl) return;
    const player = audioPlayerRef.current ?? new Audio(captured.objectUrl);
    audioPlayerRef.current = player;
    if (!player.paused) {
      player.pause();
      setIsPlaying(false);
      return;
    }
    const updatePlaying = (playing: boolean) => {
      if (audioPlayerRef.current === player) setIsPlaying(playing);
    };
    player.onended = () => updatePlaying(false);
    player.onerror = () => updatePlaying(false);
    void player.play().then(() => updatePlaying(true), () => updatePlaying(false));
  };

  const exportBackupAudio = () => {
    if (!captured) return undefined;
    const extension = captured.mediaType === 'audio/wav' ? 'wav'
      : captured.mediaType === 'audio/ogg' ? 'ogg'
      : captured.mediaType === 'audio/mpeg' ? 'mp3' : 'webm';
    return { blob: captured.blob, fileName: 'lumiband-recording.' + extension };
  };

  return {
    lifecycle,
    errorMsg,
    setErrorMsg,
    captured,
    isPlaying,
    recTimerSnap,
    startLiveMicRecording,
    stopLiveMicRecording,
    ingestAudioBlob,
    generateDemoWavClip,
    clearCaptured,
    togglePlayback,
    exportBackupAudio,
  };
}

/* ==========================================================================
   3. Focused Speaking Practice (/speaking/practice)
   Reproduces V2.1 04-speaking-practice-focused-1440x900.png & 02-speaking-practice-320x568.png
   ========================================================================== */

export function SpeakingPracticeView() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const topicParam =
    searchParams.get('topic') ??
    searchParams.get('prompt') ??
    searchParams.get('promptId');

  const {
    config,
    adapter,
    preferences,
    ownerNamespace,
    timerEngine,
    dirtyRegistry,
    orchestrator,
    refreshPipelines,
    pushToast,
  } = useLumiBand();

  const activeTopic: CatalogSpeakingItem = useMemo(
    () =>
      findSpeakingCatalogById(topicParam) ?? LUMIBAND_SPEAKING_CATALOG[0],
    [topicParam],
  );

  const [questionIdx, setQuestionIdx] = useState(0);
  const [scope, setScope] = useState<'single_part' | 'single_question'>(
    'single_part',
  );
  const [cueNotes, setCueNotes] = useState('');
  const [consentText, setConsentText] = useState(
    preferences.default_cloud_text_consent,
  );
  const [consentAudio, setConsentAudio] = useState(
    preferences.default_cloud_audio_consent,
  );
  const [activeByok, setActiveByok] =
    useState<ByokConnectionV2Response | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    setConsentText(preferences.default_cloud_text_consent);
    setConsentAudio(preferences.default_cloud_audio_consent);
  }, [preferences]);

  useEffect(() => {
    let cancelled = false;
    async function checkByok() {
      const res = await adapter.listByokConnections();
      if (!cancelled && res.ok) {
        const ready =
          res.data.items.find(
            (c) =>
              c.status === 'active' &&
              c.outbound_gate_status === 'ready_when_consented',
          ) ?? null;
        setActiveByok(ready);
      }
    }
    void checkByok();
    return () => {
      cancelled = true;
    };
  }, [adapter]);

  const isPart2 = activeTopic.part === 'part2';
  const effectiveScope = isPart2 ? 'single_part' : scope;
  const clampedQIdx = Math.min(questionIdx, activeTopic.questions.length - 1);
  const activeQuestion = activeTopic.questions[clampedQIdx];

  const booth = useAudioCaptureBooth({
    ownerNamespace,
    currentPromptForBinding: activeQuestion.text,
    recoveryScope: `practice:${activeTopic.id}:${activeQuestion.question_item_id}`,
  });

  // 60s Part 2 Preparation Timer
  const prepTimerId = `spk_prep_${activeTopic.id}`;
  const [prepSnap, setPrepSnap] = useState(() =>
    timerEngine.ensureTimer({
      ownerNamespace,
      timerId: prepTimerId,
      mode: 'countdown_practice',
      durationSeconds: 60,
    }),
  );

  useEffect(() => {
    const iv = setInterval(() => {
      setPrepSnap(timerEngine.getSnapshot(ownerNamespace, prepTimerId));
    }, 500);
    return () => clearInterval(iv);
  }, [timerEngine, ownerNamespace, prepTimerId]);

  // Register active recording or unsubmitted recorded clip in DirtyWorkspaceRegistry (V2-04)
  useEffect(() => {
    const isRecording = booth.lifecycle === 'recording' || booth.lifecycle === 'requesting_permission';
    const hasUnsubmittedClip = booth.captured !== null && !submitting;
    dirtyRegistry.upsert({
      workspaceId: 'speaking_practice_booth',
      ownerNamespace,
      titleVi: `Phòng thu Speaking (${activeTopic.title})`,
      persistenceStatus: hasUnsubmittedClip ? 'unsaved' : 'idle',
      hasActiveRecording: isRecording,
      hasPendingUpload: submitting || booth.lifecycle === 'processing',
      flushSave: async () => ({ ok: !isRecording && booth.lifecycle !== 'processing' && (!booth.captured || booth.captured.durable) }),
      exportBackupAudio: booth.exportBackupAudio,
      exportBackupTxt: () => ({
        fileName: buildSafeTxtBackupFilename(`speaking-notes-${activeTopic.id}`),
        content: `Speaking Topic: ${activeTopic.title}\nQuestion: ${activeQuestion.text}\nCue Notes:\n${cueNotes}`,
      }),
    });
    return () => dirtyRegistry.unregister('speaking_practice_booth');
  }, [
    dirtyRegistry,
    ownerNamespace,
    activeTopic,
    activeQuestion.text,
    booth.lifecycle,
    booth.captured,
    submitting,
    cueNotes,
  ]);

  const handleSubmitSpeaking = async () => {
    if (!booth.captured) return;
    if (!booth.captured.durable) {
      booth.setErrorMsg('Chưa lưu được bản thu. Tải bản sao trước khi thử lại.');
      return;
    }
    booth.setErrorMsg(null);
    setSubmitting(true);
    try {
      const useExtended =
        adapter.getActiveProfile() === 'custom-practice-v1' ||
        effectiveScope === 'single_question';

      const uploadRes = await uploadSpeakingAudio(adapter, ownerNamespace, { scope: booth.captured.localBlobId }, {
        file: booth.captured.blob,
        fileName: `speaking-${activeTopic.part}.wav`,
        part: activeTopic.part,
        profileOverride: useExtended ? 'custom-practice-v1' : undefined,
        questionId: activeTopic.id,
        questionVersion: activeTopic.version,
        sourceRecording: booth.captured.sourceKind,
        ...(effectiveScope === 'single_question'
          ? {
              questionItemId: activeQuestion.question_item_id,
              questionText: activeQuestion.text,
              questionTextSha256: sha256Utf8Sync(activeQuestion.text),
            }
          : {}),
      });

      if (!uploadRes.ok) {
        booth.setErrorMsg(
          `${uploadRes.error.userTitleVi}: ${uploadRes.error.userMessageVi}`,
        );
        return;
      }

      const outcome = await orchestrator.submitSpeaking({
        ownerNamespace,
        lockKey: `spk_practice_${activeTopic.id}_${effectiveScope === 'single_question' ? activeQuestion.question_item_id : effectiveScope}`,
        titleSnapshot: activeTopic.title,
        promptSnapshot: activeQuestion.text,
        totalDurationMsSnapshot: uploadRes.data.duration_ms,
        builderInput: {
          task: activeTopic.part,
          assessmentScope: effectiveScope,
          mode: 'daily',
          consent: {
            cloud_text: consentText,
            cloud_audio: consentAudio,
          },
          byokConnectionId: activeByok?.connection_id ?? null,
          promptTitle: activeTopic.title,
          useExtendedProfile: useExtended,
          parts: [
            {
              part: activeTopic.part,
              prompt: activeQuestion.text,
              audioArtifactId: uploadRes.data.audio_artifact_id,
              questionId: activeTopic.id,
              questionVersion: activeTopic.version,
              ...(effectiveScope === 'single_question'
                ? { questionItemId: activeQuestion.question_item_id }
                : isPart2
                  ? {
                      cueCardTopic: activeTopic.title,
                      cueCardBullets: activeTopic.cueBullets ?? null,
                      preparationSeconds: 60,
                    }
                  : {
                      orderedQuestions: activeTopic.questions,
                      topicContext: activeTopic.topicContext ?? null,
                    }),
            },
          ],
        },
        onProgress: () => refreshPipelines(),
      });

      refreshPipelines();

      if (!outcome.ok) {
        booth.setErrorMsg(
          `${outcome.userTitleVi}: ${outcome.userMessageVi}`,
        );
        return;
      }

      booth.clearCaptured();
      pushToast('Đã hoàn tất chấm bài nói!', 'success');
      const assId = outcome.assessments[0]?.assessment_id;
      if (assId) {
        router.push(
          `/speaking/result?assessment_id=${encodeURIComponent(assId)}`,
        );
      }
    } finally {
      setSubmitting(false);
    }
  };

  const isRecording = booth.lifecycle === 'recording';

  return (
    <WorkbenchShell
      studio="speaking"
      calmExam={isRecording}
    >
      <div
        className="stack-lg view-enter"
        style={{ maxWidth: 980, margin: '0 auto' }}
      >
        <div className="flex-between">
          <div
            style={{
              display: 'flex',
              gap: 8,
              alignItems: 'center',
              flexWrap: 'wrap',
            }}
          >
            <span className="badge badge-speaking">
              {activeTopic.partLabel} · {activeTopic.category}
            </span>

            {isPart2 ? (
              <span className="badge badge-neutral">
                Lượt nói dài Cue Card (1-2 phút)
              </span>
            ) : (
              <div
                className="segmented-tabs"
                style={{ padding: 2 }}
                role="group"
                aria-label="Chọn phạm vi chấm Speaking"
              >
                <button
                  type="button"
                  className={`seg-tab${effectiveScope === 'single_part' ? ' is-active' : ''}`}
                  style={{ minHeight: 32, padding: '4px 10px', fontSize: '0.78rem' }}
                  aria-pressed={effectiveScope === 'single_part'}
                  onClick={() => setScope('single_part')}
                >
                  Luyện trọn phần
                </button>
                <button
                  type="button"
                  className={`seg-tab${effectiveScope === 'single_question' ? ' is-active' : ''}`}
                  style={{ minHeight: 32, padding: '4px 10px', fontSize: '0.78rem' }}
                  aria-pressed={effectiveScope === 'single_question'}
                  onClick={() => setScope('single_question')}
                  data-testid="scope-single-question-tab"
                >
                  Luyện một câu (Không tính điểm tổng)
                </button>
              </div>
            )}
          </div>

          <GuardedLink
            href="/speaking/topics"
            className="btn btn-secondary btn-sm"
          >
            Đổi chủ đề khác
          </GuardedLink>
        </div>

        {/* 1. Primary Question / Cue Card Hero */}
        <section
          className="speaking-focus-hero stack-md"
          aria-label="Câu hỏi Speaking hiện tại"
        >
          <div className="flex-between">
            <span className="field-hint">
              Câu hỏi {clampedQIdx + 1} / {activeTopic.questions.length} ·{' '}
              {activeTopic.title}
            </span>
            {activeTopic.questions.length > 1 ? (
              <div style={{ display: 'flex', gap: 6 }}>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  disabled={clampedQIdx === 0 || isRecording}
                  onClick={() => setQuestionIdx((i) => Math.max(0, i - 1))}
                >
                  <LumiIcon name="arrowLeft" size="sm" />
                  <span>Câu trước</span>
                </button>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  disabled={
                    clampedQIdx >= activeTopic.questions.length - 1 ||
                    isRecording
                  }
                  onClick={() =>
                    setQuestionIdx((i) =>
                      Math.min(activeTopic.questions.length - 1, i + 1),
                    )
                  }
                >
                  <span>Câu tiếp</span>
                  <LumiIcon name="arrowRight" size="sm" />
                </button>
              </div>
            ) : null}
          </div>

          <h1
            style={{
              fontSize: 'clamp(1.3rem, 2vw, 1.72rem)',
              lineHeight: 1.38,
            }}
          >
            {activeQuestion.text}
          </h1>

          {isPart2 && activeTopic.cueBullets ? (
            <div className="cue-card stack-sm">
              <div className="flex-between">
                <strong>
                  Gợi ý triển khai Cue Card (60 giây chuẩn bị · 1-2 phút nói):
                </strong>
                <div
                  style={{ display: 'flex', alignItems: 'center', gap: 8 }}
                >
                  <span
                    className="mono"
                    style={{
                      fontWeight: 800,
                      fontSize: '1.1rem',
                      color: 'var(--speaking-ink)',
                    }}
                  >
                    {prepSnap.label}
                  </span>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() =>
                      setPrepSnap(
                        prepSnap.running
                          ? timerEngine.pause(ownerNamespace, prepTimerId)
                          : timerEngine.start(ownerNamespace, prepTimerId),
                      )
                    }
                  >
                    {prepSnap.running ? 'Tạm dừng' : 'Đếm 60s chuẩn bị'}
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={() =>
                      setPrepSnap(
                        timerEngine.reset(ownerNamespace, prepTimerId, 60),
                      )
                    }
                  >
                    Đặt lại
                  </button>
                </div>
              </div>

              <ul
                style={{
                  margin: 0,
                  paddingLeft: 20,
                  color: 'var(--ink-secondary)',
                  fontSize: '0.92rem',
                }}
              >
                {activeTopic.cueBullets.map((b) => (
                  <li key={b}>{b}</li>
                ))}
              </ul>

              <div className="field">
                <label className="field-label" htmlFor="cue-notes-textarea">
                  Giấy nháp từ khóa nhanh (Lưu trên thiết bị này)
                </label>
                <textarea
                  id="cue-notes-textarea"
                  className="textarea"
                  rows={2}
                  value={cueNotes}
                  onChange={(e) => setCueNotes(e.target.value)}
                  placeholder="Ghi nhanh 4-5 từ khóa dàn ý trước khi bấm thu..."
                />
              </div>
            </div>
          ) : null}
        </section>

        {/* 2. Coral Recording Booth */}
        <section
          className="recorder-booth stack-md"
          aria-label="Bàn thu âm và nộp bài"
        >
          <div className="flex-between">
            <div
              style={{
                display: 'flex',
                gap: 8,
                alignItems: 'center',
                flexWrap: 'wrap',
              }}
            >
              <span
                className={`badge ${isRecording ? 'badge-danger' : booth.captured ? 'badge-success' : 'badge-neutral'}`}
                data-testid="speaking-capture-status-badge"
              >
                {isRecording
                  ? '● Đang ghi âm trực tiếp qua Micro'
                  : booth.captured
                    ? `✓ Đã có bản thu hợp lệ (${booth.captured.displayDuration})`
                    : 'Sẵn sàng thu âm'}
              </span>

              {booth.captured?.sourceKind === 'synthetic_fixture' ? (
                <span className="badge badge-warning">
                  Tệp âm thanh mẫu Demo ngoại tuyến (Không phải giọng thu thật)
                </span>
              ) : null}
            </div>

            {activeByok ? (
              <span className="badge badge-success">
                Đã gắn Azure Speech F0 ({activeByok.region})
              </span>
            ) : (
              <span className="badge badge-neutral">
                Chưa gắn Azure Speech F0 · P sẽ giữ Chưa chấm
              </span>
            )}
          </div>

          {booth.errorMsg ? (
            <div
              className="banner banner-danger"
              role="alert"
              data-testid="speaking-booth-error"
            >
              <div className="stack-xs">
                <span>{booth.errorMsg}</span>
                {booth.captured?.objectUrl && !booth.captured.durable ? (
                  <a className="btn btn-secondary btn-sm" href={booth.captured.objectUrl}
                    download={booth.exportBackupAudio()?.fileName}>Tải bản sao âm thanh</a>
                ) : null}
              </div>
            </div>
          ) : null}

          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              gap: 22,
              flexWrap: 'wrap',
              padding: '10px 0',
            }}
          >
            <button
              type="button"
              className={`mic-record-btn${isRecording ? ' is-recording' : ''}`}
              onClick={() =>
                isRecording
                  ? booth.stopLiveMicRecording()
                  : void booth.startLiveMicRecording()
              }
              aria-label={isRecording ? 'Dừng thu âm' : 'Bắt đầu thu âm Micro'}
              data-testid="mic-record-toggle-button"
            >
              <LumiIcon name={isRecording ? 'stop' : 'mic'} size="lg" />
            </button>

            <div className="stack-xs">
              <div
                className="mono"
                style={{
                  fontSize: '2.1rem',
                  fontWeight: 800,
                  lineHeight: 1,
                }}
                data-testid="speaking-duration-readout"
              >
                {isRecording
                  ? booth.recTimerSnap.label
                  : booth.captured
                    ? booth.captured.displayDuration
                    : '00:00'}
              </div>
              <span className="field-hint">
                {isRecording
                  ? 'Nhấn nút đỏ để kết thúc lượt thu'
                  : isPart2
                    ? 'Khuyến nghị 01:00 - 02:00 cho Cue Card Part 2'
                    : 'Khuyến nghị 00:20 - 00:45 cho mỗi câu trả lời'}
              </span>
            </div>
          </div>

          {/* Honest Waveform Bars (Only active during live recording or after verified audio capture!) */}
          <div
            className={`waveform-bars${isRecording ? ' is-recording' : booth.captured ? ' is-recorded' : ''}`}
            aria-hidden="true"
          >
            {Array.from({ length: 28 }, (_, idx) => {
              const heightPx = isRecording
                ? 18 + ((idx * 17 + booth.recTimerSnap.elapsedSeconds * 11) % 42)
                : booth.captured
                  ? 16 + ((idx * 13 + (booth.captured.byteLength % 19)) % 36)
                  : 14;
              return (
                <div
                  key={idx}
                  className="wave-bar"
                  style={{ height: `${heightPx}px` }}
                />
              );
            })}
          </div>

          <div className="flex-between">
            <div
              style={{
                display: 'flex',
                gap: 8,
                flexWrap: 'wrap',
                alignItems: 'center',
              }}
            >
              <label
                className="btn btn-secondary btn-sm"
                style={{ cursor: 'pointer' }}
              >
                <LumiIcon name="upload" size="sm" />
                <span>Tải tệp âm thanh (.wav/.webm/.mp3 ≤ 25MB)</span>
                <input
                  type="file"
                  accept=".wav,.mp3,.webm,.ogg,.flac,audio/*"
                  className="sr-only"
                  disabled={isRecording}
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    e.target.value = '';
                    if (f) void booth.ingestAudioBlob(f, 'file_upload');
                  }}
                  data-testid="speaking-audio-file-input"
                />
              </label>

              {config.apiMode === 'fixture' ? (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  disabled={isRecording}
                  onClick={() => void booth.generateDemoWavClip(5)}
                  data-testid="generate-demo-wav-button"
                >
                  Tạo tệp WAV mẫu 5s (Demo)
                </button>
              ) : null}

              {booth.captured && booth.captured.objectUrl ? (
                <>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={booth.togglePlayback}
                  >
                    <LumiIcon
                      name={booth.isPlaying ? 'pause' : 'play'}
                      size="sm"
                    />
                    <span>{booth.isPlaying ? 'Tạm dừng' : 'Nghe lại'}</span>
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={booth.clearCaptured}
                  >
                    Xóa thu lại
                  </button>
                </>
              ) : null}
            </div>

            {booth.captured && !booth.captured.paShortEligible ? (
              <span className="badge badge-warning">
                Bản thu trên 30 giây: vượt khung chấm phát âm ngắn một lượt
              </span>
            ) : null}
          </div>

          <div className="consent-box">
            <strong style={{ fontSize: '0.86rem' }}>
              Xác nhận quyền xử lý dữ liệu lượt nộp này
            </strong>
            <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap' }}>
              <label className="consent-check">
                <input
                  type="checkbox"
                  checked={consentAudio}
                  onChange={(e) => setConsentAudio(e.target.checked)}
                  data-testid="speaking-consent-audio"
                />
                <span>Cho phép xử lý tệp âm thanh để gỡ băng &amp; phát âm</span>
              </label>
              <label className="consent-check">
                <input
                  type="checkbox"
                  checked={consentText}
                  onChange={(e) => setConsentText(e.target.checked)}
                  data-testid="speaking-consent-text"
                />
                <span>Cho phép AI chấm nhận xét trên nội dung bài nói</span>
              </label>
            </div>
          </div>

          <div
            className="flex-between"
            style={{
              paddingTop: 8,
              borderTop: '1px solid var(--border-subtle)',
            }}
          >
            <span className="field-hint">
              Câu hỏi và chữ ký tệp âm thanh sẽ được đóng băng trước khi gửi
              chấm.
            </span>
            <button
              type="button"
              className="btn btn-speaking btn-lg"
              disabled={!booth.captured || isRecording || submitting}
              onClick={() => void handleSubmitSpeaking()}
              data-testid="submit-speaking-button"
            >
              <LumiIcon name="sparkles" size="sm" />
              <span>
                {submitting ? 'Đang gửi bài nói...' : 'Nộp chấm bài nói này'}
              </span>
              <LumiIcon name="arrowRight" size="sm" />
            </button>
          </div>
        </section>
      </div>
    </WorkbenchShell>
  );
}

/* ==========================================================================
   4. Custom Speaking Studio (/speaking/custom)
   Reproduces V2.1 05-speaking-custom-c22-1440x900.png + Bound Audio SHA-256 Guard
   ========================================================================== */

export function SpeakingCustomView() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestedQuestionId = searchParams.get('question_id');

  const {
    config,
    adapter,
    preferences,
    ownerNamespace,
    workspaceStore,
    dirtyRegistry,
    orchestrator,
    refreshPipelines,
    pushToast,
  } = useLumiBand();

  const [customQuestionId, setCustomQuestionId] = useState<string | null>(null);
  const [title, setTitle] = useState('');
  const [part, setPart] = useState<SpeakingPart>('part1');
  const [questionItemId, setQuestionItemId] = useState(() =>
    `qi_${createStrongUuid().slice(0, 8)}`,
  );
  const [promptText, setPromptText] = useState('');
  const [cueBulletsRaw, setCueBulletsRaw] = useState('');
  const [topicContext, setTopicContext] = useState('');
  const [prepNotes, setPrepNotes] = useState('');
  const [saveStatus, setSaveStatus] = useState<PersistenceSaveStatus>('idle');
  const [baseRevision, setBaseRevision] = useState(0);

  const [consentText, setConsentText] = useState(
    preferences.default_cloud_text_consent,
  );
  const [consentAudio, setConsentAudio] = useState(
    preferences.default_cloud_audio_consent,
  );
  const [savingToBank, setSavingToBank] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const sessionIdRef = useRef(createStrongUuid());

  useEffect(() => {
    setConsentText(preferences.default_cloud_text_consent);
    setConsentAudio(preferences.default_cloud_audio_consent);
  }, [preferences]);

  useEffect(() => {
    let cancelled = false;
    async function hydrate() {
      if (requestedQuestionId) {
        const qRes = await adapter.getQuestion(requestedQuestionId);
        if (!cancelled && qRes.ok && qRes.data.skill === 'speaking') {
          const q: CustomPracticeQuestionBankItemV2 = qRes.data;
          setCustomQuestionId(q.source === 'custom' ? q.question_id : null);
          setTitle(q.title ?? '');
          setPart(
            q.task === 'part2'
              ? 'part2'
              : q.task === 'part3'
                ? 'part3'
                : 'part1',
          );
          setPromptText(q.prompt);
          if (q.speaking_context?.questions?.[0]) {
            setQuestionItemId(q.speaking_context.questions[0].question_item_id);
          }
          if (q.speaking_context?.cue_card_bullets) {
            setCueBulletsRaw(q.speaking_context.cue_card_bullets.join('\n'));
          }
          return;
        }
      }

      const saved = workspaceStore.loadSpeakingCustomDraft(ownerNamespace);
      if (!cancelled && saved) {
        sessionIdRef.current = saved.sessionId;
        setCustomQuestionId(saved.customQuestionId);
        setTitle(saved.title);
        setPart(saved.part);
        setQuestionItemId(saved.questionItemId);
        setPromptText(saved.promptText);
        setCueBulletsRaw(saved.cueBullets.join('\n'));
        setTopicContext(saved.topicContext);
        setPrepNotes(saved.prepNotes);
        setBaseRevision(saved.revision);
        setSaveStatus(saved.promptText.trim() ? 'saved_locally' : 'idle');
      }
    }
    void hydrate();
    return () => {
      cancelled = true;
    };
  }, [requestedQuestionId, adapter, workspaceStore, ownerNamespace]);

  const booth = useAudioCaptureBooth({
    ownerNamespace,
    currentPromptForBinding: promptText,
    recoveryScope: `custom:${requestedQuestionId ?? 'draft'}:${part}`,
  });

  const isPart2 = part === 'part2';
  const effectiveScope = isPart2 ? 'single_part' : 'single_question';
  const promptEditedAfterRecording =
    booth.captured !== null &&
    booth.captured.boundQuestionSha256 !== sha256Utf8Sync(promptText);

  const persistDraft = useCallback(
    (nextPrompt?: string, nextTitle?: string): { ok: boolean } => {
      const pText = nextPrompt ?? promptText;
      const tText = nextTitle ?? title;
      const res = workspaceStore.saveSpeakingCustomDraft({
        ownerNamespace,
        expectedBaseRevision: baseRevision,
        draft: {
          ownerNamespace,
          sessionId: sessionIdRef.current,
          customQuestionId,
          title: tText,
          part,
          scope: effectiveScope,
          questionItemId,
          promptText: pText,
          cueTopic: tText,
          cueBullets: cueBulletsRaw
            .split('\n')
            .map((b) => b.trim())
            .filter(Boolean),
          topicContext,
          prepNotes,
          clip: null,
        },
      });
      if (res.ok) {
        setBaseRevision(res.record.revision);
        setSaveStatus(pText.trim() ? 'saved_locally' : 'idle');
        return { ok: true };
      }
      setSaveStatus(res.status);
      return { ok: false };
    },
    [
      promptText,
      title,
      workspaceStore,
      ownerNamespace,
      baseRevision,
      customQuestionId,
      part,
      effectiveScope,
      questionItemId,
      cueBulletsRaw,
      topicContext,
      prepNotes,
    ],
  );

  useEffect(() => {
    dirtyRegistry.upsert({
      workspaceId: 'speaking_custom_workspace',
      ownerNamespace,
      titleVi: title.trim() || 'Câu hỏi Speaking tự tạo',
      persistenceStatus:
        booth.captured !== null ? 'unsaved' : saveStatus,
      hasActiveRecording: booth.lifecycle === 'recording' || booth.lifecycle === 'requesting_permission',
      hasPendingUpload: submitting || booth.lifecycle === 'processing',
      flushSave: async () => booth.lifecycle === 'processing' || (booth.captured && !booth.captured.durable)
        ? { ok: false } : persistDraft(),
      exportBackupAudio: booth.exportBackupAudio,
      exportBackupTxt: () => ({
        fileName: buildSafeTxtBackupFilename('custom-speaking'),
        content: `Title: ${title}\nPart: ${part}\nPrompt:\n${promptText}\nNotes:\n${prepNotes}`,
      }),
    });
    return () => dirtyRegistry.unregister('speaking_custom_workspace');
  }, [
    dirtyRegistry,
    ownerNamespace,
    title,
    booth.captured,
    booth.lifecycle,
    saveStatus,
    submitting,
    persistDraft,
    part,
    promptText,
    prepNotes,
  ]);

  const handleSaveToBank = async () => {
    if (!promptText.trim()) {
      booth.setErrorMsg('Vui lòng nhập câu hỏi tiếng Anh trước khi lưu vào Kho đề.');
      return;
    }
    setSavingToBank(true);
    try {
      const bullets = cueBulletsRaw
        .split('\n')
        .map((b) => b.trim())
        .filter(Boolean);
      const res = await adapter.createCustomQuestion({
        idempotencyKey: createStrongUuid(),
        payload: {
          title: title.trim() || promptText.trim().slice(0, 60),
          skill: 'speaking',
          task: part,
          prompt: promptText,
          speaking_context: isPart2
            ? {
                cue_card_topic: title.trim() || promptText.trim().slice(0, 60),
                cue_card_bullets:
                  bullets.length > 0
                    ? bullets
                    : ['Main points you want to cover'],
                preparation_seconds: 60,
              }
            : {
                questions: [
                  {
                    question_item_id: questionItemId,
                    position: 1,
                    text: promptText,
                  },
                ],
                topic_context: topicContext.trim() || null,
              },
        },
      });
      if (!res.ok) {
        booth.setErrorMsg(res.error.userMessageVi);
        return;
      }
      setCustomQuestionId(res.data.question_id);
      if (res.data.speaking_context?.questions?.[0]) {
        setQuestionItemId(
          res.data.speaking_context.questions[0].question_item_id,
        );
      }
      pushToast('Đã lưu câu hỏi Speaking vào Kho đề của tôi!', 'success');
    } finally {
      setSavingToBank(false);
    }
  };

  const handleSubmitCustomSpeaking = async () => {
    if (!booth.captured || !promptText.trim()) return;
    if (promptEditedAfterRecording) {
      booth.setErrorMsg(
        'Nội dung câu hỏi đã thay đổi sau khi bạn thu âm. Vui lòng thu lại bản mới khớp đúng câu hỏi hiện tại.',
      );
      return;
    }

    setSubmitting(true);
    booth.setErrorMsg(null);
    try {
      if (!booth.captured.durable) {
        booth.setErrorMsg('Chưa lưu được bản thu. Tải bản sao trước khi thử lại.');
        return;
      }
      const upRes = await uploadSpeakingAudio(adapter, ownerNamespace, { scope: booth.captured.localBlobId }, {
        file: booth.captured.blob,
        fileName: `custom-${part}.wav`,
        part,
        profileOverride: 'custom-practice-v1',
        customQuestionId,
        sourceRecording: booth.captured.sourceKind,
        ...(effectiveScope === 'single_question'
          ? {
              questionItemId,
              questionText: promptText,
              questionTextSha256: sha256Utf8Sync(promptText),
            }
          : {}),
      });
      if (!upRes.ok) {
        booth.setErrorMsg(upRes.error.userMessageVi);
        return;
      }

      const bullets = cueBulletsRaw
        .split('\n')
        .map((b) => b.trim())
        .filter(Boolean);

      const outcome = await orchestrator.submitSpeaking({
        ownerNamespace,
        lockKey: 'custom_speaking_submit',
        sessionId: sessionIdRef.current,
        titleSnapshot: title.trim() || 'Câu hỏi Speaking tự tạo',
        promptSnapshot: promptText,
        totalDurationMsSnapshot: upRes.data.duration_ms,
        builderInput: {
          task: part,
          assessmentScope: effectiveScope,
          mode: 'daily',
          customQuestionId,
          promptTitle: title.trim() || null,
          consent: {
            cloud_text: consentText,
            cloud_audio: consentAudio,
          },
          useExtendedProfile: true,
          parts: [
            {
              part,
              prompt: promptText,
              audioArtifactId: upRes.data.audio_artifact_id,
              ...(effectiveScope === 'single_question'
                ? { questionItemId }
                : {
                    cueCardTopic: title.trim() || promptText.slice(0, 60),
                    cueCardBullets: bullets.length > 0 ? bullets : null,
                    preparationSeconds: 60,
                  }),
            },
          ],
        },
        onProgress: () => refreshPipelines(),
      });

      refreshPipelines();
      if (!outcome.ok) {
        booth.setErrorMsg(`${outcome.userTitleVi}: ${outcome.userMessageVi}`);
        return;
      }

      booth.clearCaptured();
      const assId = outcome.assessments[0]?.assessment_id;
      if (assId) {
        router.push(
          `/speaking/result?assessment_id=${encodeURIComponent(assId)}`,
        );
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <WorkbenchShell studio="speaking">
      <div className="stack-lg view-enter">
        <div className="flex-between">
          <div className="stack-xs">
            <span
              className="badge badge-speaking"
              style={{ width: 'fit-content' }}
            >
              Tự tạo câu hỏi Nói · Ràng buộc bản thu khớp đúng đề
            </span>
            <h1>Tự Nhập Câu Hỏi Speaking &amp; Thu Âm Luyện Tập</h1>
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={savingToBank}
            onClick={() => void handleSaveToBank()}
            data-testid="save-custom-speaking-to-bank"
          >
            <LumiIcon name="bookmark" size="sm" />
            <span>
              {savingToBank ? 'Đang lưu...' : 'Lưu vào Kho đề của tôi'}
            </span>
          </button>
        </div>

        <div className="grid-2" style={{ alignItems: 'start' }}>
          {/* Left Form: Only fields relevant to chosen Part (§5.5) */}
          <div className="card stack-md">
            <div className="field">
              <label className="field-label" htmlFor="cs-part">
                Chọn phần thi Speaking
              </label>
              <select
                id="cs-part"
                className="select"
                value={part}
                onChange={(e) => {
                  const nextPart = e.target.value as SpeakingPart;
                  setPart(nextPart);
                  booth.clearCaptured();
                }}
                data-testid="custom-speaking-part-select"
              >
                <option value="part1">
                  Part 1 - Luyện một câu hỏi phản xạ ngắn (Không gán điểm tổng)
                </option>
                <option value="part2">
                  Part 2 - Lượt nói dài Cue Card 1-2 phút
                </option>
                <option value="part3">
                  Part 3 - Luyện một câu hỏi thảo luận sâu (Không gán điểm tổng)
                </option>
              </select>
            </div>

            <div className="field">
              <label className="field-label" htmlFor="cs-title">
                Tiêu đề gợi nhớ
              </label>
              <input
                id="cs-title"
                className="input"
                type="text"
                value={title}
                onChange={(e) => {
                  setTitle(e.target.value);
                  persistDraft(promptText, e.target.value);
                }}
                placeholder="Ví dụ: Chủ đề Công nghệ giáo dục buổi 4..."
              />
            </div>

            <div className="field">
              <label className="field-label" htmlFor="cs-prompt">
                {isPart2
                  ? 'Đề bài Cue Card tiếng Anh'
                  : 'Câu hỏi tiếng Anh cần luyện trả lời'}
              </label>
              <textarea
                id="cs-prompt"
                className="textarea"
                rows={3}
                value={promptText}
                onChange={(e) => {
                  setPromptText(e.target.value);
                  persistDraft(e.target.value, title);
                }}
                placeholder="Nhập nguyên văn câu hỏi Speaking tiếng Anh..."
                data-testid="custom-speaking-prompt-input"
              />
            </div>

            {isPart2 ? (
              <div className="field">
                <label className="field-label" htmlFor="cs-bullets">
                  Các ý gợi ý trên Cue Card (Mỗi dòng 1 ý)
                </label>
                <textarea
                  id="cs-bullets"
                  className="textarea"
                  rows={3}
                  value={cueBulletsRaw}
                  onChange={(e) => setCueBulletsRaw(e.target.value)}
                  placeholder={'Where it is\nWhen you went there\nWhy it impressed you'}
                />
              </div>
            ) : part === 'part3' ? (
              <div className="field">
                <label className="field-label" htmlFor="cs-ctx">
                  Bối cảnh chủ đề thảo luận (Tùy chọn)
                </label>
                <input
                  id="cs-ctx"
                  className="input"
                  type="text"
                  value={topicContext}
                  onChange={(e) => setTopicContext(e.target.value)}
                  placeholder="Ví dụ: Urban planning and public libraries"
                />
              </div>
            ) : null}
          </div>

          {/* Right Recording Booth */}
          <div className="recorder-booth stack-md">
            <div className="flex-between">
              <strong>Bàn thu âm cho câu hỏi tự tạo</strong>
              <span className="badge badge-speaking">
                {isPart2 ? 'Chấm trọn Cue Card' : 'Luyện một câu'}
              </span>
            </div>

            {promptEditedAfterRecording ? (
              <div
                className="banner banner-warning"
                role="alert"
                data-testid="stale-bound-audio-warning"
              >
                <div>
                  <strong>Câu hỏi vừa được chỉnh sửa sau khi thu âm:</strong>{' '}
                  Để tránh chấm lệch đề, vui lòng thu âm lại bản mới khớp câu
                  hỏi hiện tại.
                </div>
              </div>
            ) : null}

            {booth.errorMsg ? (
              <div
                className="banner banner-danger"
                role="alert"
                data-testid="custom-speaking-error"
              >
                <div className="stack-xs">
                <span>{booth.errorMsg}</span>
                {booth.captured?.objectUrl && !booth.captured.durable ? (
                  <a className="btn btn-secondary btn-sm" href={booth.captured.objectUrl}
                    download={booth.exportBackupAudio()?.fileName}>Tải bản sao âm thanh</a>
                ) : null}
              </div>
              </div>
            ) : null}

            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 18,
                padding: '8px 0',
              }}
            >
              <button
                type="button"
                className={`mic-record-btn${booth.lifecycle === 'recording' ? ' is-recording' : ''}`}
                disabled={!promptText.trim()}
                onClick={() =>
                  booth.lifecycle === 'recording'
                    ? booth.stopLiveMicRecording()
                    : void booth.startLiveMicRecording()
                }
                aria-label="Thu âm câu trả lời"
              >
                <LumiIcon
                  name={booth.lifecycle === 'recording' ? 'stop' : 'mic'}
                  size="lg"
                />
              </button>
              <div className="stack-xs">
                <div className="mono" style={{ fontSize: '1.8rem', fontWeight: 800 }}>
                  {booth.lifecycle === 'recording'
                    ? booth.recTimerSnap.label
                    : booth.captured
                      ? booth.captured.displayDuration
                      : '00:00'}
                </div>
                <span className="field-hint">
                  {!promptText.trim()
                    ? 'Nhập câu hỏi bên trái trước khi thu âm'
                    : 'Bấm biểu tượng Micro hoặc chọn tệp âm thanh'}
                </span>
              </div>
            </div>

            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <label
                className="btn btn-secondary btn-sm"
                style={{ cursor: 'pointer' }}
              >
                <LumiIcon name="upload" size="sm" />
                <span>Tải tệp âm thanh</span>
                <input
                  type="file"
                  accept=".wav,.mp3,.webm,.ogg,.flac,audio/*"
                  className="sr-only"
                  disabled={!promptText.trim()}
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    e.target.value = '';
                    if (f) void booth.ingestAudioBlob(f, 'file_upload');
                  }}
                />
              </label>

              {config.apiMode === 'fixture' ? (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  disabled={!promptText.trim()}
                  onClick={() => void booth.generateDemoWavClip(4)}
                  data-testid="custom-speaking-demo-wav"
                >
                  Tạo WAV mẫu 4s (Demo)
                </button>
              ) : null}
            </div>

            <div className="consent-box">
              <label className="consent-check">
                <input
                  type="checkbox"
                  checked={consentAudio}
                  onChange={(e) => setConsentAudio(e.target.checked)}
                />
                <span>Cho phép xử lý tệp âm thanh ở lượt nộp này</span>
              </label>
              <label className="consent-check">
                <input
                  type="checkbox"
                  checked={consentText}
                  onChange={(e) => setConsentText(e.target.checked)}
                />
                <span>Cho phép AI chấm nhận xét nội dung bài nói</span>
              </label>
            </div>

            <button
              type="button"
              className="btn btn-speaking btn-lg"
              disabled={
                !booth.captured ||
                !promptText.trim() ||
                promptEditedAfterRecording ||
                submitting
              }
              onClick={() => void handleSubmitCustomSpeaking()}
              data-testid="custom-speaking-submit-button"
            >
              <LumiIcon name="sparkles" size="sm" />
              <span>
                {submitting ? 'Đang gửi chấm...' : 'Nộp chấm câu trả lời này'}
              </span>
            </button>
          </div>
        </div>
      </div>
    </WorkbenchShell>
  );
}

/* ==========================================================================
   5. Full 3-Part Speaking Session (/speaking/mock)
   Remediates V2-02: Requires 3 distinct valid artifacts; verifies IndexedDB blobs across reload!
   ========================================================================== */

export function SpeakingFullExamView() {
  const router = useRouter();
  const {
    config,
    adapter,
    preferences,
    ownerNamespace,
    workspaceStore,
    audioRepo,
    dirtyRegistry,
    orchestrator,
    refreshPipelines,
  } = useLumiBand();

  const p1Default = findSpeakingCatalogById('spk-p1-neighborhood-01')!;
  const p2Default = findSpeakingCatalogById('spk-p2-quiet-place-02')!;
  const p3Default = findSpeakingCatalogById('spk-p3-public-space-03')!;

  const [session, setSession] = useState<FullSpeakingSessionRecord>(() => {
    const restored = workspaceStore.loadActiveFullSpeakingSession(ownerNamespace);
    if (restored) return restored;
    return {
      schemaVersion: 3,
      kind: 'speaking_full_exam',
      ownerNamespace,
      sessionId: createStrongUuid(),
      currentPart: 'part1',
      part1TopicId: p1Default.id,
      part1PromptSnapshot: p1Default.prompt,
      part2TopicId: p2Default.id,
      part2PromptSnapshot: p2Default.prompt,
      part2PrepNotes: '',
      part3TopicId: p3Default.id,
      part3PromptSnapshot: p3Default.prompt,
      clips: {},
      deadlineAtMs: null,
      activePipelineId: null,
      revision: 0,
      lastWriterTabId: '',
      updatedAtIso: new Date().toISOString(),
    };
  });

  const [verifiedBlobs, setVerifiedBlobs] = useState<
    Partial<Record<SpeakingPart, Blob>>
  >({});
  const [consentText, setConsentText] = useState(
    preferences.default_cloud_text_consent,
  );
  const [consentAudio, setConsentAudio] = useState(
    preferences.default_cloud_audio_consent,
  );
  const [rejectMsg, setRejectMsg] = useState<string | null>(null);
  const [restoring, setRestoring] = useState(true);
  const [mediaWarnings, setMediaWarnings] = useState<Partial<Record<SpeakingPart, string>>>({});
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    setConsentText(preferences.default_cloud_text_consent);
    setConsentAudio(preferences.default_cloud_audio_consent);
  }, [preferences]);

  // §10.1: On restore, verify each referenced IndexedDB blob actually exists! Never treat missing blob as ready!
  useEffect(() => {
    let cancelled = false;
    async function verifyRestoredClips() {
      const restored =
        workspaceStore.loadActiveFullSpeakingSession(ownerNamespace);
      if (!restored) {
        if (!cancelled) setRestoring(false);
        return;
      }
      const warnings: Partial<Record<SpeakingPart, string>> = {};
      const foundBlobs: Partial<Record<SpeakingPart, Blob>> = {};
      const validClips: Partial<Record<SpeakingPart, SpeakingPartClipMeta>> =
        {};

      for (const p of ['part1', 'part2', 'part3'] as const) {
        const meta = restored.clips[p];
        if (!meta) continue;
        const prompt = p === 'part1' ? restored.part1PromptSnapshot : p === 'part2'
          ? restored.part2PromptSnapshot : restored.part3PromptSnapshot;
        if (meta.part !== p || meta.questionTextSnapshot !== prompt || meta.questionTextSha256 !== sha256Utf8Sync(prompt)) {
          warnings[p] = 'Bản thu không còn khớp với câu hỏi.';
          continue;
        }
        const rec = meta.localBlobId ? await audioRepo.getBlob(ownerNamespace, meta.localBlobId) : null;
        if (rec && rec.blob.size === meta.byteLength && rec.sha256 === meta.sha256) {
          foundBlobs[p] = rec.blob;
          validClips[p] = meta;
        }
        if (meta.uploadedArtifactId) {
          const remote = await adapter.getSpeakingAudioArtifact(meta.uploadedArtifactId, 'custom-practice-v1');
          if (remote.ok && remote.data.audio_artifact_id === meta.uploadedArtifactId
            && remote.data.part === p && remote.data.sha256 === meta.sha256) {
            validClips[p] = meta;
          } else if (foundBlobs[p]) {
            warnings[p] = 'Bản thu còn trên thiết bị. Chưa xác nhận được tệp trên máy chủ.';
          } else {
            warnings[p] = 'Không khôi phục được bản thu từ thiết bị hoặc máy chủ.';
          }
        } else if (!foundBlobs[p]) {
          warnings[p] = 'Không tìm thấy bản thu trên thiết bị hoặc bản thu không còn nguyên vẹn.';
        }
      }

      if (!cancelled) {
        setVerifiedBlobs(foundBlobs);
        setMediaWarnings(warnings);
        setRestoring(false);
        setSession({ ...restored, clips: validClips });
      }
    }
    void verifyRestoredClips();
    return () => {
      cancelled = true;
    };
  }, [workspaceStore, audioRepo, adapter, ownerNamespace]);

  const activePrompt =
    session.currentPart === 'part1'
      ? session.part1PromptSnapshot
      : session.currentPart === 'part2'
        ? session.part2PromptSnapshot
        : session.part3PromptSnapshot;

  const booth = useAudioCaptureBooth({
    ownerNamespace,
    currentPromptForBinding: activePrompt,
    currentPartForBinding: session.currentPart,
  });

  const lastAppliedClip = useRef<string | null>(null);
  const currentSession = useRef(session);
  currentSession.current = session;
  const mountedOwner = useRef<string | null>(ownerNamespace);
  useEffect(() => {
    mountedOwner.current = ownerNamespace;
    return () => { mountedOwner.current = null; };
  }, [ownerNamespace]);
  const [captureRetry, setCaptureRetry] = useState(0);
  const saveSession = useCallback((next: FullSpeakingSessionRecord) =>
    withOperationLock('full-speaking-session:' + ownerNamespace, async () => (
      workspaceStore.saveFullSpeakingSession({ ownerNamespace, expectedBaseRevision: next.revision, session: next })
    ), (reason) => ({
      ok: false as const,
      status: 'save_failed' as const,
      errorCode: 'storage_unavailable' as const,
      messageVi: reason === 'busy' ? 'Một thẻ khác đang lưu bản thu. Hãy thử lưu lại.'
        : SECURE_OPERATION_MESSAGE_VI,
    })),
  [ownerNamespace, workspaceStore]);

  // Bind the clip to the Part captured at recording or file-selection time.
  useEffect(() => {
    const captured = booth.captured;
    if (restoring || !captured?.boundPart || lastAppliedClip.current === captured.localBlobId) return;
    lastAppliedClip.current = captured.localBlobId;
    if (!captured.durable) return;
    const partKey = captured.boundPart;
    const clipMeta: SpeakingPartClipMeta = {
      part: partKey,
      questionItemId: null,
      questionTextSnapshot: captured.boundPrompt,
      questionTextSha256: captured.boundQuestionSha256,
      localBlobId: captured.localBlobId,
      uploadedArtifactId: null,
      mediaType: captured.mediaType,
      byteLength: captured.byteLength,
      durationMs: captured.durationMs,
      sha256: captured.sha256,
      recordedAtIso: new Date().toISOString(),
    };

    const nextSession = {
      ...currentSession.current,
      clips: { ...currentSession.current.clips, [partKey]: clipMeta },
    };
    void saveSession(nextSession).then((saved) => {
      if (mountedOwner.current !== ownerNamespace) return;
      if (saved.ok) {
        setSession((current) => ({ ...saved.record, currentPart: current.currentPart }));
        setMediaWarnings((previous) => ({ ...previous, [partKey]: undefined }));
        setVerifiedBlobs((prev) => ({ ...prev, [partKey]: captured.blob }));
        booth.clearCaptured();
      } else {
        booth.setErrorMsg(saved.messageVi);
      }
    });
  }, [booth, restoring, captureRetry, saveSession, ownerNamespace]);

  const recordedCount = (['part1', 'part2', 'part3'] as const).filter(
    (p) => Boolean(session.clips[p]),
  ).length;

  useEffect(() => {
    dirtyRegistry.upsert({
      workspaceId: 'speaking_full_exam_room',
      ownerNamespace,
      titleVi: 'Phòng luyện Full Speaking 3 Parts',
      persistenceStatus: booth.captured ? 'unsaved' : recordedCount > 0 ? 'saved_locally' : 'idle',
      hasActiveRecording: booth.lifecycle === 'recording' || booth.lifecycle === 'requesting_permission',
      hasPendingUpload: submitting || booth.lifecycle === 'processing',
      flushSave: async () => ({
        ok: booth.lifecycle !== 'recording' && booth.lifecycle !== 'requesting_permission'
          && booth.lifecycle !== 'processing' && !booth.captured,
      }),
      exportBackupAudio: booth.exportBackupAudio,
      exportBackupTxt: () => ({
        fileName: buildSafeTxtBackupFilename('full-speaking-notes'),
        content: `Part 2 Notes:\n${session.part2PrepNotes}`,
      }),
    });
    return () => dirtyRegistry.unregister('speaking_full_exam_room');
  }, [
    dirtyRegistry,
    ownerNamespace,
    recordedCount,
    booth.lifecycle,
    booth.captured,
    submitting,
    session.part2PrepNotes,
  ]);

  const handleSubmitFullSpeaking = async () => {
    if (submitting || restoring) return;
    const epoch = adapter.getAuthEpoch();
    setRejectMsg(null);
    const missingParts = (['part1', 'part2', 'part3'] as const).filter(
      (p) => !session.clips[p],
    );
    // V2-02: Strict rejection when any of the 3 parts is missing (ZERO ghost submission or Band 6.5!)
    if (missingParts.length > 0) {
      setRejectMsg(
        `Chưa thể nộp bài Full Speaking vì còn thiếu bản thu âm cho: ${missingParts.map((m) => m.toUpperCase()).join(', ')}. Hệ thống không bao giờ tự cấp điểm khi thiếu bản thu.`,
      );
      return;
    }

    setSubmitting(true);
    try {
      const uploadedIds: Record<SpeakingPart, string> = {
        part1: '',
        part2: '',
        part3: '',
      };
      let totalMs = 0;
      let latestSession = session;

      for (const p of ['part1', 'part2', 'part3'] as const) {
        if (epoch !== adapter.getAuthEpoch()) return;
        const meta = latestSession.clips[p]!;
        totalMs += meta.durationMs ?? 0;
        if (meta.uploadedArtifactId) {
          const known = await adapter.getSpeakingAudioArtifact(meta.uploadedArtifactId, 'custom-practice-v1');
          if (epoch !== adapter.getAuthEpoch()) return;
          if (!known.ok || known.data.part !== p || known.data.audio_artifact_id !== meta.uploadedArtifactId
            || known.data.sha256 !== meta.sha256) {
            setRejectMsg(known.ok || known.error.httpStatus === 404
              ? 'Bản thu đã tải không còn khớp. Hãy chọn tệp gốc hoặc thu lại phần này.'
              : known.error.userMessageVi);
            return;
          }
          uploadedIds[p] = known.data.audio_artifact_id;
          continue;
        }
        const blob = verifiedBlobs[p];
        if (!blob) {
          setRejectMsg(
            `Không tìm thấy dữ liệu âm thanh cục bộ của ${p.toUpperCase()}. Vui lòng thu lại phần này.`,
          );
          return;
        }
        const up = await uploadSpeakingAudio(adapter, ownerNamespace, { scope: session.sessionId + ':' + p + ':' + meta.localBlobId }, {
          file: blob,
          fileName: `full-${p}.wav`,
          part: p,
          profileOverride: 'custom-practice-v1',
          questionId:
            p === 'part1'
              ? session.part1TopicId
              : p === 'part2'
                ? session.part2TopicId
                : session.part3TopicId,
        });
        if (epoch !== adapter.getAuthEpoch()) return;
        if (!up.ok) {
          setRejectMsg(up.error.userMessageVi);
          return;
        }
        uploadedIds[p] = up.data.audio_artifact_id;
        const saved = await saveSession({
          ...latestSession,
          clips: { ...latestSession.clips, [p]: { ...meta, uploadedArtifactId: up.data.audio_artifact_id } },
        });
        if (epoch !== adapter.getAuthEpoch() || mountedOwner.current !== ownerNamespace) return;
        if (!saved.ok) {
          setRejectMsg(saved.messageVi);
          return;
        }
        latestSession = saved.record;
        setSession(latestSession);
      }

      if (epoch !== adapter.getAuthEpoch()) return;
      const outcome = await orchestrator.submitSpeaking({
        ownerNamespace,
        lockKey: `full_speaking_${session.sessionId}`,
        sessionId: session.sessionId,
        titleSnapshot: 'Bài luyện Full Speaking đủ 3 Parts',
        promptSnapshot: `${session.part1PromptSnapshot} | ${session.part2PromptSnapshot} | ${session.part3PromptSnapshot}`,
        totalDurationMsSnapshot: totalMs,
        builderInput: {
          task: 'speaking_full',
          assessmentScope: 'full_speaking',
          mode: 'daily',
          consent: {
            cloud_text: consentText,
            cloud_audio: consentAudio,
          },
          useExtendedProfile: true,
          parts: [
            {
              part: 'part1',
              prompt: session.part1PromptSnapshot,
              questionId: session.part1TopicId,
              audioArtifactId: uploadedIds.part1,
            },
            {
              part: 'part2',
              prompt: session.part2PromptSnapshot,
              questionId: session.part2TopicId,
              audioArtifactId: uploadedIds.part2,
            },
            {
              part: 'part3',
              prompt: session.part3PromptSnapshot,
              questionId: session.part3TopicId,
              audioArtifactId: uploadedIds.part3,
            },
          ],
        },
        onProgress: () => refreshPipelines(),
      });

      refreshPipelines();
      if (!outcome.ok) {
        setRejectMsg(`${outcome.userTitleVi}: ${outcome.userMessageVi}`);
        return;
      }

      await withOperationLock('full-speaking-session:' + ownerNamespace, async () => {
        if (workspaceStore.loadActiveFullSpeakingSession(ownerNamespace)?.sessionId === session.sessionId) {
          workspaceStore.resetActiveFullSpeakingSession(ownerNamespace);
        }
      }, () => undefined);
      const assId = outcome.assessments[0]?.assessment_id;
      if (assId) {
        router.push(
          `/speaking/result?assessment_id=${encodeURIComponent(assId)}`,
        );
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <WorkbenchShell studio="speaking" calmExam>
      <div className="stack-lg">
        <div className="flex-between">
          <div className="stack-xs">
            <span
              className="badge badge-speaking"
              style={{ width: 'fit-content' }}
            >
              Full Speaking · Yêu cầu đủ 3 bản thu riêng biệt
            </span>
            <h1>Phòng Luyện Full Speaking (Part 1 · Part 2 · Part 3)</h1>
          </div>
          <span className="badge badge-neutral mono">
            Đã thu {recordedCount} / 3 phần
          </span>
        </div>

        {rejectMsg ? (
          <div
            className="banner banner-danger"
            role="alert"
            data-testid="full-speaking-rejected-banner"
          >
            <div>{rejectMsg}</div>
          </div>
        ) : null}

        {/* 3-Part Progress Tracker */}
        <div className="part-tracker-grid">
          {(['part1', 'part2', 'part3'] as const).map((p, idx) => {
            const clip = session.clips[p];
            const isActive = session.currentPart === p;
            return (
              <button
                key={p}
                type="button"
                className={`part-slot${clip ? ' is-recorded' : ''}${isActive ? ' is-active' : ''}`}
                disabled={submitting || restoring}
                onClick={() => setSession({ ...session, currentPart: p })}
                data-testid={`full-speaking-slot-${p}`}
              >
                <div className="flex-between">
                  <strong>Part {idx + 1}</strong>
                  <span
                    className={`badge ${clip ? 'badge-success' : 'badge-neutral'}`}
                  >
                    {clip?.uploadedArtifactId ? 'Đã tải lên'
                      : clip ? `Đã lưu · ${formatDurationMsOrUnknown(clip.durationMs)}`
                        : 'Chưa thu'}
                  </span>
                </div>
                <p className="field-hint" style={{ marginTop: 4 }}>
                  {mediaWarnings[p] ?? (idx === 0 ? 'Phản xạ giao tiếp ngắn'
                    : idx === 1 ? 'Lượt nói dài Cue Card' : 'Thảo luận học thuật')}
                </p>
              </button>
            );
          })}
        </div>

        <section className="speaking-focus-hero stack-md">
          <span className="badge badge-speaking" style={{ width: 'fit-content' }}>
            Đang mở: {session.currentPart.toUpperCase()}
          </span>
          <h2 style={{ fontSize: '1.35rem' }}>{activePrompt}</h2>
        </section>

        <section className="recorder-booth stack-md">
          {booth.errorMsg ? (
            <div className="banner banner-danger" role="alert">
              <div className="stack-xs">
                <span>{booth.errorMsg}</span>
                {booth.captured?.objectUrl ? (
                  <a className="btn btn-secondary btn-sm" href={booth.captured.objectUrl} download={booth.exportBackupAudio()?.fileName}>
                    Tải bản sao âm thanh
                  </a>
                ) : null}
                {booth.captured?.durable ? (
                  <button className="btn btn-secondary btn-sm" type="button" onClick={() => {
                    lastAppliedClip.current = null;
                    setCaptureRetry((value) => value + 1);
                  }}>Thử lưu lại bản thu</button>
                ) : null}
              </div>
            </div>
          ) : null}

          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 18,
              flexWrap: 'wrap',
            }}
          >
            <button
              type="button"
              className={`mic-record-btn${booth.lifecycle === 'recording' ? ' is-recording' : ''}`}
              onClick={() =>
                booth.lifecycle === 'recording'
                  ? booth.stopLiveMicRecording()
                  : void booth.startLiveMicRecording()
              }
              disabled={submitting || restoring}
              aria-label={`Thu âm cho ${session.currentPart}`}
            >
              <LumiIcon
                name={booth.lifecycle === 'recording' ? 'stop' : 'mic'}
                size="lg"
              />
            </button>

            <div className="stack-xs">
              <strong>
                {session.clips[session.currentPart]
                  ? `Đã lưu bản thu cho ${session.currentPart.toUpperCase()} (${formatDurationMsOrUnknown(session.clips[session.currentPart]!.durationMs)})`
                  : `Thu âm lượt nói cho ${session.currentPart.toUpperCase()}`}
              </strong>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <label
                  className="btn btn-secondary btn-sm"
                  style={{ cursor: 'pointer' }}
                >
                  <LumiIcon name="upload" size="sm" />
                  <span>Tải tệp âm thanh cho {session.currentPart.toUpperCase()}</span>
                  <input
                    type="file"
                    disabled={submitting || restoring}
                    accept=".wav,.mp3,.webm,.ogg,.flac,audio/*"
                    className="sr-only"
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      e.target.value = '';
                      if (f) void booth.ingestAudioBlob(f, 'file_upload');
                    }}
                  />
                </label>

                {config.apiMode === 'fixture' ? (
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={() =>
                      void booth.generateDemoWavClip(
                        session.currentPart === 'part2' ? 6 : 4,
                      )
                    }
                    disabled={submitting || restoring}
                    data-testid={`record-demo-wav-${session.currentPart}`}
                  >
                    Ghi WAV mẫu cho {session.currentPart.toUpperCase()} (Demo)
                  </button>
                ) : null}
              </div>
            </div>
          </div>

          <div className="consent-box">
            <div className="flex-between">
              <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap' }}>
                <label className="consent-check">
                  <input
                    type="checkbox"
                    checked={consentAudio}
                    onChange={(e) => setConsentAudio(e.target.checked)}
                    data-testid="full-speaking-consent-audio"
                  />
                  <span>Cho phép xử lý 3 bản thu âm ở lượt nộp này</span>
                </label>
                <label className="consent-check">
                  <input
                    type="checkbox"
                    checked={consentText}
                    onChange={(e) => setConsentText(e.target.checked)}
                    data-testid="full-speaking-consent-text"
                  />
                  <span>Cho phép AI chấm nhận xét bài nói</span>
                </label>
              </div>

              <button
                type="button"
                className="btn btn-speaking btn-lg"
                disabled={submitting}
                onClick={() => void handleSubmitFullSpeaking()}
                data-testid="full-speaking-submit-button"
              >
                <LumiIcon name="sparkles" size="sm" />
                <span>
                  {submitting
                    ? 'Đang tải 3 bản thu & chấm bài...'
                    : `Nộp bài Full Speaking (${recordedCount}/3 Parts)`}
                </span>
              </button>
            </div>
          </div>
        </section>
      </div>
    </WorkbenchShell>
  );
}

/* ==========================================================================
   6. Speaking Result, History & Progress (/speaking/result, /speaking/history, /speaking/progress)
   ========================================================================== */

export function SpeakingResultView() {
  const searchParams = useSearchParams();
  const assessmentId = searchParams.get('assessment_id');
  const { adapter } = useLumiBand();

  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [assessment, setAssessment] =
    useState<CustomPracticeAssessmentV2Response | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoading(true);
      setErrorMsg(null);
      let targetId = assessmentId;
      if (!targetId) {
        const list = await adapter.listAssessments({
          skill: 'speaking',
          limit: 1,
        });
        if (!cancelled && list.ok && list.data.items[0]) {
          targetId = list.data.items[0].assessment_id;
        }
      }
      if (!targetId) {
        if (!cancelled) {
          setErrorMsg('Chưa có báo cáo Speaking nào được chọn.');
          setLoading(false);
        }
        return;
      }
      const res = await adapter.getAssessment(targetId);
      if (cancelled) return;
      if (!res.ok) {
        setErrorMsg(res.error.userMessageVi);
        setLoading(false);
        return;
      }
      setAssessment(res.data as CustomPracticeAssessmentV2Response);
      setLoading(false);
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [adapter, assessmentId]);

  if (loading) {
    return (
      <WorkbenchShell studio="speaking">
        <div className="card mimi-companion" role="status">
          <MimiMascot pose="processing" />
          <div className="mimi-companion-body">
            <strong>Đang tải báo cáo kết quả Speaking...</strong>
          </div>
        </div>
      </WorkbenchShell>
    );
  }

  if (errorMsg || !assessment) {
    return (
      <WorkbenchShell studio="speaking">
        <div className="card stack-md">
          <div className="mimi-companion">
            <MimiMascot pose="empty" size="lg" />
            <div className="mimi-companion-body stack-xs">
              <h1>Chưa tìm thấy báo cáo Speaking</h1>
              <p style={{ color: 'var(--ink-secondary)' }}>{errorMsg}</p>
            </div>
          </div>
          <div>
            <GuardedLink
              href="/speaking/practice"
              className="btn btn-speaking"
            >
              Vào phòng thu Speaking
            </GuardedLink>
          </div>
        </div>
      </WorkbenchShell>
    );
  }

  const audioEvidences = assessment.evidence.filter(
    (e): e is AudioEvidenceV2 => e.kind === 'audio',
  );

  return (
    <WorkbenchShell studio="speaking">
      <div className="stack-lg view-enter">
        <section
          className="card flex-between"
          data-testid="speaking-result-summary-card"
        >
          <div className="stack-sm" style={{ flex: 1, minWidth: 260 }}>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <span className="badge badge-speaking">
                {assessment.assessment_scope === 'full_speaking' ? 'Full Speaking' : assessment.task.toUpperCase()} ·{' '}
                {assessment.assessment_scope === 'single_question'
                  ? 'Luyện một câu'
                  : assessment.assessment_scope === 'full_speaking'
                    ? 'Trọn 3 Parts'
                    : 'Theo từng Part'}
              </span>
              <span
                className={`badge ${assessment.quality === 'incomplete' ? 'badge-warning' : 'badge-brand'}`}
              >
                {assessment.quality === 'incomplete'
                  ? 'Phản hồi luyện tập (Không đủ điều kiện tính điểm tổng)'
                  : 'Ước lượng luyện tập tạm thời'}
              </span>
            </div>
            <h1>
              {assessment.assessment_scope === 'full_speaking'
                ? 'Báo cáo luyện nói đủ 3 phần'
                : assessment.prompt_snapshot?.title ?? assessment.prompt_snapshot?.prompt.slice(0, 84)
                  ?? 'Báo cáo phân tích bài nói'}
            </h1>
            <p className="field-hint">
              Ước lượng phục vụ tự luyện riêng cho lượt nói này, không phải điểm
              thi IELTS Overall 4 kỹ năng.
            </p>
          </div>

          <div
            className={`band-pill-xl${assessment.overall_estimate === null ? ' band-pill-null' : ''}`}
            style={
              assessment.overall_estimate !== null
                ? { background: 'var(--speaking-accent)' }
                : undefined
            }
            data-testid="speaking-overall-band-pill"
          >
            <span className="band-num">
              {assessment.overall_estimate !== null
                ? assessment.overall_estimate.toFixed(1)
                : 'Chưa chấm'}
            </span>
            <span className="band-lbl">
              {assessment.overall_estimate !== null
                ? 'Band ước lượng'
                : 'Giữ trung thực'}
            </span>
          </div>
        </section>

        {assessment.limitations.length > 0 ? (
          <div
            className="banner banner-warning"
            data-testid="speaking-limitations-banner"
          >
            <div className="stack-xs">
              <strong>Lưu ý minh bạch về phạm vi chấm của lượt nói này:</strong>
              {assessment.limitations.map((lim) => (
                <div key={lim.code}>
                  • {localizeSpeakingLimitationVi(lim)}
                </div>
              ))}
            </div>
          </div>
        ) : null}

        <div className="grid-2">
          {assessment.criteria.map((crit) => (
            <div
              key={crit.code}
              className="card stack-sm"
              data-testid={`speaking-criterion-${crit.code}`}
            >
              <div className="flex-between">
                <strong>Tiêu chí {crit.code}</strong>
                <span
                  className={`badge mono ${crit.band === null ? 'badge-warning' : 'badge-speaking'}`}
                >
                  {crit.band !== null
                    ? `Band ${crit.band.toFixed(1)}`
                    : 'Chưa chấm'}
                </span>
              </div>
              <p style={{ fontSize: '0.92rem', color: 'var(--ink-secondary)' }}>
                {crit.code === 'P' && crit.band === null
                  ? 'Chưa có đủ dữ liệu âm thanh đã được phân tích để chấm phát âm.'
                  : crit.rationale_vi ?? crit.rationale}
              </p>
            </div>
          ))}
        </div>

        {/* Verbatim ASR Transcript & Verified Timestamp Evidence */}
        <div className="grid-2" style={{ alignItems: 'start' }}>
          <section className="card stack-md">
            <div className="flex-between">
              <h3>Văn bản gỡ băng từ bản thu</h3>
              {assessment.speaking_transcript ? (
                <span className="badge badge-neutral mono">
                  {formatDurationMsOrUnknown(
                    assessment.speaking_transcript.decoded_duration_ms,
                  )}
                </span>
              ) : null}
            </div>

            {assessment.speaking_transcript &&
            assessment.speaking_transcript.segments.length > 0 ? (
              <div className="stack-sm">
                {assessment.speaking_transcript.segments.map((seg) => (
                  <div key={seg.id} className="card card-paper stack-xs">
                    <div className="flex-between">
                      <span className="badge badge-speaking">
                        {seg.part.toUpperCase()}
                      </span>
                      <span className="field-hint mono">
                        {(seg.start_ms / 1000).toFixed(1)}s -{' '}
                        {(seg.end_ms / 1000).toFixed(1)}s
                      </span>
                    </div>
                    <p>{seg.verbatim_text}</p>
                  </div>
                ))}
              </div>
            ) : (
              <div className="annotated-reader">
                {assessment.speaking_transcript?.raw_text ??
                  'Chưa có văn bản gỡ băng.'}
              </div>
            )}
          </section>

          <section className="card stack-md">
            <h3>Bằng chứng mốc thời gian &amp; Luyện tiếp</h3>
            {audioEvidences.length === 0 ? (
              <p className="field-hint">
                Không có đoạn trích thời gian riêng cho lượt nói này.
              </p>
            ) : (
              audioEvidences.map((ev) => (
                <div key={ev.id} className="card card-paper stack-xs">
                  <div className="flex-between">
                    <span className="badge badge-speaking">{ev.criterion}</span>
                    <span className="mono field-hint">
                      {(ev.start_ms / 1000).toFixed(1)}s -{' '}
                      {(ev.end_ms / 1000).toFixed(1)}s
                    </span>
                  </div>
                  {ev.transcript_quote ? (
                    <p style={{ fontWeight: 650 }}>
                      &ldquo;{ev.transcript_quote}&rdquo;
                    </p>
                  ) : null}
                  {ev.comment ? (
                    <p className="field-hint">{ev.comment}</p>
                  ) : null}
                </div>
              ))
            )}

            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
              <GuardedLink
                href="/speaking/practice"
                className="btn btn-speaking btn-sm"
              >
                <LumiIcon name="mic" size="sm" />
                <span>Thu âm lượt luyện tiếp theo</span>
              </GuardedLink>
              <GuardedLink
                href="/providers"
                className="btn btn-secondary btn-sm"
              >
                Cấu hình Azure Speech F0
              </GuardedLink>
            </div>
          </section>
        </div>
      </div>
    </WorkbenchShell>
  );
}

export function SpeakingHistoryView() {
  const { adapter } = useLumiBand();
  const [items, setItems] = useState<
    ReadonlyArray<CustomPracticeAssessmentHistoryItemV2>
  >([]);
  const [loading, setLoading] = useState(true);

  const loadHistory = useCallback(async () => {
    const epoch = adapter.getAuthEpoch();
    const res = await adapter.listAssessments({ skill: 'speaking', limit: 40 });
    if (epoch !== adapter.getAuthEpoch()) return;
    if (res.ok) setItems(res.data.items);
    setLoading(false);
  }, [adapter]);

  useEffect(() => { void loadHistory(); }, [loadHistory]);

  return (
    <WorkbenchShell studio="speaking">
      <div className="stack-lg view-enter">
        <div className="flex-between">
          <div className="stack-xs">
            <h1>Nhật Ký Bài Nói Đã Chấm</h1>
            <p style={{ color: 'var(--ink-secondary)' }}>
              Bao gồm cả các câu hỏi lẻ luyện phản xạ và các lượt nói theo Part
              của riêng tài khoản này.
            </p>
          </div>
          <GuardedLink
            href="/speaking/practice"
            className="btn btn-speaking btn-sm"
          >
            + Thu bài mới
          </GuardedLink>
        </div>

        <PendingSubmissionList skill="speaking" onRefresh={loadHistory} />

        {loading ? (
          <div className="card">Đang tải nhật ký Speaking...</div>
        ) : items.length === 0 ? (
          <div className="card mimi-companion">
            <MimiMascot pose="empty" size="lg" />
            <div className="mimi-companion-body stack-xs">
              <strong>Chưa có bài nộp Speaking nào trong tài khoản này</strong>
              <p className="field-hint">
                Lịch sử chỉ lưu các lượt thu bạn thực sự gửi chấm.
              </p>
            </div>
            <GuardedLink
              href="/speaking/practice"
              className="btn btn-speaking btn-sm"
            >
              Vào phòng thu
            </GuardedLink>
          </div>
        ) : (
          <div className="card table-wrap">
            <table className="data-table data-table-responsive">
              <thead>
                <tr>
                  <th scope="col">Chủ đề / Câu hỏi</th>
                  <th scope="col">Phạm vi</th>
                  <th scope="col">Band ước lượng</th>
                  <th scope="col">Chi tiết</th>
                </tr>
              </thead>
              <tbody>
                {items.map((it) => (
                  <tr key={it.assessment_id}>
                    <td data-label="Chủ đề">
                      <strong>
                        {it.prompt_title ??
                          `Bài nói ${it.task.toUpperCase()}`}
                      </strong>
                    </td>
                    <td data-label="Phạm vi">
                      <span className="badge badge-speaking">
                        {it.assessment_scope === 'single_question'
                          ? 'Luyện một câu'
                          : it.task.toUpperCase()}
                      </span>
                    </td>
                    <td data-label="Band" className="mono">
                      {it.overall_estimate !== null
                        ? it.overall_estimate.toFixed(1)
                        : 'Chưa chấm'}
                    </td>
                    <td data-label="Chi tiết">
                      <GuardedLink
                        href={`/speaking/result?assessment_id=${encodeURIComponent(it.assessment_id)}`}
                        className="btn btn-secondary btn-sm"
                      >
                        Xem báo cáo
                      </GuardedLink>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </WorkbenchShell>
  );
}

export function SpeakingProgressView() {
  const { adapter, authState } = useLumiBand();
  const [items, setItems] = useState<
    ReadonlyArray<CustomPracticeAssessmentHistoryItemV2>
  >([]);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const res = await adapter.listAssessments({
        skill: 'speaking',
        limit: 50,
      });
      if (!cancelled && res.ok) setItems(res.data.items);
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [adapter]);

  const isDemo =
    authState === 'demo_sandbox' || adapter.adapterKind === 'fixture';
  const eligibleRealScored = eligibleProgress(items, 'speaking', !isDemo);

  return (
    <WorkbenchShell studio="speaking">
      <div className="stack-lg view-enter">
        <div className="stack-xs">
          <h1>Tiến Độ 4 Tiêu Chí Speaking</h1>
          <p style={{ color: 'var(--ink-secondary)' }}>
            Chỉ tổng hợp từ các bài nói đủ điểm xác thực (không cộng gộp các câu
            luyện lẻ một câu và không tính bài thử nghiệm Demo).
          </p>
        </div>

        {eligibleRealScored.length === 0 ? (
          <div
            className="card mimi-companion"
            data-testid="speaking-progress-empty"
          >
            <MimiMascot pose="empty" size="lg" />
            <div className="mimi-companion-body stack-xs">
              <strong>
                {isDemo
                  ? 'Đang ở Chế độ Demo thử nghiệm - Không tính thống kê học viên thật'
                  : 'Chưa đủ bài nói có điểm tổng xác thực để vẽ biểu đồ tiến độ'}
              </strong>
              <p className="field-hint">
                Khi bạn hoàn thành các lượt chấm Speaking đầy đủ (kèm phân tích
                phát âm hợp lệ) trên máy chủ thật, xu hướng điểm sẽ hiển thị tại
                đây.
              </p>
            </div>
            <GuardedLink
              href="/speaking/practice"
              className="btn btn-speaking btn-sm"
            >
              Vào phòng thu Speaking
            </GuardedLink>
          </div>
        ) : (
          <div className="grid-2">
            <div className="card stack-xs">
              <span className="field-hint">Số bài nói đủ điểm xác thực</span>
              <strong className="mono" style={{ fontSize: '2rem' }}>
                {eligibleRealScored.length}
              </strong>
            </div>
            <div className="card stack-xs">
              <span className="field-hint">Điểm gần nhất</span>
              <strong
                className="mono"
                style={{ fontSize: '2rem', color: 'var(--speaking-ink)' }}
              >
                Band {eligibleRealScored[0].overall_estimate.toFixed(1)}
              </strong>
            </div>
          </div>
        )}
      </div>
    </WorkbenchShell>
  );
}
