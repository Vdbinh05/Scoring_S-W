'use client';

import React, {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from 'react';
import Link from 'next/link';
import { AssessmentCritiqueSheet } from '@/components/AssessmentCritiqueSheet';
import { useLab } from '@/components/LabProvider';
import {
  IconAlert,
  IconCheck,
  IconClock,
  IconInfo,
  IconMic,
  IconMicOff,
  IconRefresh,
  IconUpload,
} from '@/components/StudioIcons';
import { validateAudioUploadMetadataAndHeader } from '@/lib/audio-validation';
import {
  type AssessmentResponse,
  findFeatureCapability,
  isFeatureMockReady,
} from '@/lib/contracts';
import {
  countWritingWords,
  formatMinutesSeconds,
} from '@/lib/draft-idempotency';
import { SYNTHETIC_QUESTION_BANK } from '@/lib/i18n';
import {
  type FakeRecorderHandle,
  SpeakingCaptureController,
  type SpeakingCaptureSnapshot,
} from '@/lib/speaking-capture-controller';

function pickSupportedRecorderMime(): string {
  if (typeof window === 'undefined' || typeof MediaRecorder === 'undefined') {
    return '';
  }
  const candidates = [
    'audio/webm;codecs=opus',
    'audio/webm',
    'audio/ogg;codecs=opus',
    'audio/mp4',
  ];
  for (const c of candidates) {
    if (
      typeof MediaRecorder.isTypeSupported === 'function' &&
      MediaRecorder.isTypeSupported(c)
    ) {
      return c;
    }
  }
  return '';
}

async function probeBrowserAudioDecode(blob: Blob): Promise<boolean> {
  if (typeof window === 'undefined' || typeof Audio === 'undefined') {
    return true;
  }
  return new Promise((resolve) => {
    const probeUrl = URL.createObjectURL(blob);
    const audio = new Audio();
    let settled = false;
    const finish = (ok: boolean) => {
      if (settled) return;
      settled = true;
      audio.src = '';
      URL.revokeObjectURL(probeUrl);
      resolve(ok);
    };
    const timeout = setTimeout(() => {
      // Allow live MediaRecorder WebM chunks that passed EBML header verification
      finish(true);
    }, 1200);
    audio.onloadedmetadata = () => {
      clearTimeout(timeout);
      finish(true);
    };
    audio.onerror = () => {
      clearTimeout(timeout);
      finish(false);
    };
    audio.preload = 'metadata';
    audio.src = probeUrl;
  });
}

interface ParsedSpeakingPrompt {
  leadText: string;
  cueBullets: string[];
  numberedQuestions: string[];
}

function parseSpeakingPromptEn(rawPromptEn: string): ParsedSpeakingPrompt {
  const cleaned = rawPromptEn
    .replace(/^\[Synthetic Practice Item\]\s*/i, '')
    .trim();

  // Format Part 2 Cue Cards ("... You should say: a, b, c, and explain ...")
  const cueMarker = 'You should say:';
  const cueIdx = cleaned.indexOf(cueMarker);
  if (cueIdx !== -1) {
    const before = cleaned
      .slice(0, cueIdx)
      .replace(/^Cue Card\s*\([^)]*\):\s*/i, '')
      .trim();
    const after = cleaned.slice(cueIdx + cueMarker.length).trim();
    const rawBullets = after
      .replace(/\.$/, '')
      .split(/,\s+(?=what\b|who\b|where\b|when\b|how\b|why\b|whether\b|and\s+explain\b)/i)
      .map((s) => s.trim())
      .filter(Boolean);
    return {
      leadText: before,
      cueBullets: rawBullets.length > 1 ? rawBullets : [after],
      numberedQuestions: [],
    };
  }

  // Format Part 1 & Part 3 numbered question sets ("(1) ... (2) ... (3) ...")
  if (cleaned.includes('(1)')) {
    const firstIdx = cleaned.indexOf('(1)');
    const lead = cleaned
      .slice(0, firstIdx)
      .replace(/:\s*$/, '')
      .trim();
    const rest = cleaned.slice(firstIdx);
    const questions = rest
      .split(/\(\d+\)\s*/)
      .map((q) => q.trim())
      .filter(Boolean);
    if (questions.length > 0) {
      return {
        leadText: lead,
        cueBullets: [],
        numberedQuestions: questions,
      };
    }
  }

  return {
    leadText: cleaned,
    cueBullets: [],
    numberedQuestions: [],
  };
}

export default function SpeakingDeskPage() {
  const {
    locale,
    adapterMode,
    fixtureEngine,
    session,
    sessionLoading,
    defaultCloudConsent,
    setDefaultCloudConsent,
    subscribeSessionReset,
    capabilities,
    draftStore,
    announcePolite,
    announceAssertive,
  } = useLab();

  const baseId = useId();

  const [mode, setMode] = useState<'daily' | 'mock'>('daily');
  const [part, setPart] = useState<'part1' | 'part2' | 'part3'>('part2');
  const [selectedPromptId, setSelectedPromptId] = useState<string | null>(null);
  const [captureSnapshot, setCaptureSnapshot] =
    useState<SpeakingCaptureSnapshot>({
      recorderState: 'idle',
      activeTrackCount: 0,
      audioBlob: null,
      audioUrl: null,
      audioSourceKind: null,
      errorName: null,
    });
  const [recordingSeconds, setRecordingSeconds] = useState<number>(0);
  const [mediaError, setMediaError] = useState<string | null>(null);
  const [mediaErrorKind, setMediaErrorKind] = useState<
    'permission_denied' | 'other' | null
  >(null);

  // Part 2 dedicated 60s preparation timer & local scratchpad
  const [prepRemainingSec, setPrepRemainingSec] = useState<number>(60);
  const [prepRunning, setPrepRunning] = useState<boolean>(false);
  const [part2Notes, setPart2Notes] = useState<string>('');

  const [transcript, setTranscript] = useState<string>('');
  const [transcriptErr, setTranscriptErr] = useState<string | null>(null);
  const [assessment, setAssessment] = useState<AssessmentResponse | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  const transcriptRef = useRef<HTMLTextAreaElement | null>(null);
  const recordStartMsRef = useRef<number>(0);
  const uploadTokenRef = useRef<number>(0);
  const mountedRef = useRef<boolean>(true);
  const localeRef = useRef(locale);
  localeRef.current = locale;

  const controllerRef = useRef<SpeakingCaptureController | null>(null);
  if (!controllerRef.current) {
    controllerRef.current = new SpeakingCaptureController({
      requestAudioStream: async () => {
        if (
          typeof navigator === 'undefined' ||
          !navigator.mediaDevices ||
          typeof navigator.mediaDevices.getUserMedia !== 'function' ||
          typeof MediaRecorder === 'undefined'
        ) {
          const err = new Error('Direct microphone capture unsupported');
          err.name = 'NotSupportedError';
          throw err;
        }
        return navigator.mediaDevices.getUserMedia({ audio: true });
      },
      createRecorder: (stream) => {
        const mimeType = pickSupportedRecorderMime();
        const rec = mimeType
          ? new MediaRecorder(stream as unknown as MediaStream, { mimeType })
          : new MediaRecorder(stream as unknown as MediaStream);
        return rec as unknown as FakeRecorderHandle;
      },
      onStateChange: (snap) => {
        setCaptureSnapshot((prev) => {
          if (
            prev.recorderState !== 'recording' &&
            snap.recorderState === 'recording'
          ) {
            recordStartMsRef.current = Date.now();
            setRecordingSeconds(0);
          }
          if (
            prev.recorderState !== 'recorded' &&
            snap.recorderState === 'recorded' &&
            snap.audioSourceKind === 'mic'
          ) {
            announcePolite(
              localeRef.current === 'vi'
                ? 'Đã dừng thu âm và ngắt kết nối micro. Bạn có thể nghe lại bản thu trước khi gửi.'
                : 'Recording stopped and microphone released. Review playback before submitting.',
            );
          }
          if (snap.errorName === 'EmptyRecordingError') {
            const msg =
              localeRef.current === 'vi'
                ? 'Bản thu chưa ghi nhận được âm thanh (0 byte). Bạn hãy kiểm tra lại micro hoặc chọn tệp ghi âm có sẵn.'
                : 'Recorded audio contained 0 bytes. Please check your microphone input or upload an audio recording.';
            setMediaErrorKind('other');
            setMediaError(msg);
            announceAssertive(msg);
          }
          return snap;
        });
      },
    });
  }

  const {
    recorderState,
    activeTrackCount,
    audioBlob,
    audioUrl,
    audioSourceKind,
  } = captureSnapshot;
  const cloudAudioConsent = sessionLoading ? false : defaultCloudConsent;

  useEffect(() => {
    if (typeof window !== 'undefined') {
      const qs = new URLSearchParams(window.location.search);
      const qMode = qs.get('mode');
      if (qMode === 'mock' || qMode === 'daily') {
        setMode(qMode);
      }
      const qPart = qs.get('part');
      if (qPart === 'part1' || qPart === 'part2' || qPart === 'part3') {
        setPart(qPart);
      }
      const qPrompt = qs.get('prompt');
      if (qPrompt) {
        const matched = SYNTHETIC_QUESTION_BANK.find(
          (p) => p.skill === 'speaking' && p.id === qPrompt,
        );
        if (
          matched &&
          (matched.task === 'part1' ||
            matched.task === 'part2' ||
            matched.task === 'part3')
        ) {
          setPart(matched.task);
          setSelectedPromptId(matched.id);
        }
      }
    }
  }, []);

  const activePrompt = useMemo(
    () =>
      (selectedPromptId
        ? SYNTHETIC_QUESTION_BANK.find(
            (p) =>
              p.skill === 'speaking' &&
              p.task === part &&
              p.id === selectedPromptId,
          )
        : undefined) ??
      SYNTHETIC_QUESTION_BANK.find(
        (p) => p.skill === 'speaking' && p.task === part,
      ) ??
      SYNTHETIC_QUESTION_BANK[4],
    [part, selectedPromptId],
  );

  const parsedPrompt = useMemo(
    () => parseSpeakingPromptEn(activePrompt.promptEn),
    [activePrompt.promptEn],
  );

  const transcriptWordCount = useMemo(
    () => countWritingWords(transcript),
    [transcript],
  );

  const part2NoteRows = useMemo(() => {
    const lineCount = part2Notes.split('\n').length;
    return Math.max(5, Math.min(12, lineCount + 1));
  }, [part2Notes]);

  // FE-004: Immediately release mic tracks, revoke ObjectURLs, and invalidate pending getUserMedia / uploads
  // on route exit, unmount, pagehide, and logout / session reset.
  useEffect(() => {
    mountedRef.current = true;
    controllerRef.current?.mount();
    const onPageHide = () => {
      uploadTokenRef.current += 1;
      controllerRef.current?.teardown();
    };
    const unsubSessionReset = subscribeSessionReset(() => {
      uploadTokenRef.current += 1;
      controllerRef.current?.teardown();
      setRecordingSeconds(0);
      setMediaError(null);
      setMediaErrorKind(null);
      setStatusMessage(null);
      setAssessment(null);
    });
    window.addEventListener('pagehide', onPageHide);
    return () => {
      mountedRef.current = false;
      uploadTokenRef.current += 1;
      window.removeEventListener('pagehide', onPageHide);
      unsubSessionReset();
      controllerRef.current?.teardown({ unmounting: true });
    };
  }, [subscribeSessionReset]);

  useEffect(() => {
    if (recorderState !== 'recording') return;
    const id = setInterval(() => {
      const sec = Math.floor((Date.now() - recordStartMsRef.current) / 1000);
      setRecordingSeconds(Math.max(0, sec));
    }, 500);
    return () => clearInterval(id);
  }, [recorderState]);

  useEffect(() => {
    if (!prepRunning) return;
    const id = setInterval(() => {
      setPrepRemainingSec((prev) => {
        if (prev <= 1) {
          setPrepRunning(false);
          announcePolite(
            locale === 'vi'
              ? 'Đã hết 60 giây chuẩn bị Part 2. Bạn có thể bấm Bắt đầu thu âm khi sẵn sàng.'
              : 'Part 2 60-second preparation time is complete. Press Start Recording when ready.',
          );
          return 0;
        }
        return prev - 1;
      });
    }, 1000);
    return () => clearInterval(id);
  }, [announcePolite, locale, prepRunning]);

  const speakingCap = findFeatureCapability(
    capabilities,
    'speaking.assessment',
    'speaking',
    'speaking_full',
  );
  const speakingMockReady = isFeatureMockReady(speakingCap);
  const isLiveSpeakingUnavailable =
    adapterMode === 'live' &&
    capabilities !== null &&
    (!speakingCap || speakingCap.status === 'unavailable');
  const azureProvider = capabilities?.providers.find(
    (p) => p.provider_id === 'azure-speech',
  );
  const azureReady = azureProvider?.status === 'ready';

  const handleStartRecording = async () => {
    if (recorderState === 'starting' || recorderState === 'recording') return;
    uploadTokenRef.current += 1;
    setMediaError(null);
    setMediaErrorKind(null);
    setStatusMessage(null);

    const res = await controllerRef.current?.start();
    if (!mountedRef.current || !res) return;

    if (res.ok) {
      announcePolite(
        locale === 'vi'
          ? 'Đang thu âm qua micro.'
          : 'Microphone recording started.',
      );
      return;
    }

    if (res.reason === 'media_error') {
      const reason = res.errorName ?? 'MicrophoneError';
      if (reason === 'NotAllowedError' || reason === 'PermissionDeniedError') {
        const msg =
          locale === 'vi'
            ? 'Trình duyệt đang tạm khóa quyền Micro. Bạn có thể cấp quyền lại trên thanh địa chỉ hoặc tải tệp thu âm sẵn bên dưới.'
            : 'Microphone access is blocked by your browser. Allow microphone access in the address bar or upload an existing recording below.';
        setMediaErrorKind('permission_denied');
        setMediaError(msg);
        announceAssertive(msg);
        return;
      }

      const msg =
        reason === 'NotSupportedError'
          ? locale === 'vi'
            ? 'Trình duyệt hiện tại chưa hỗ trợ thu âm trực tiếp. Bạn có thể tải tệp âm thanh có sẵn hoặc luyện nội dung qua bản chép lời.'
            : 'Direct microphone recording is unavailable in this browser. Please upload an audio recording or practice via transcript below.'
          : reason === 'NotFoundError' || reason === 'DevicesNotFoundError'
            ? locale === 'vi'
              ? 'Chưa tìm thấy micro đầu vào. Bạn hãy cắm tai nghe có mic rồi thử lại, hoặc tải tệp ghi âm có sẵn.'
              : 'No microphone input device was detected. Connect a headset or upload an existing recording below.'
            : reason === 'NotReadableError' || reason === 'TrackStartError'
              ? locale === 'vi'
                ? 'Micro đang bận ở một ứng dụng khác. Bạn hãy đóng ứng dụng gọi thoại khác rồi thử lại, hoặc tải tệp ghi âm có sẵn.'
                : 'Your microphone is currently in use by another app. Close other audio apps and retry, or upload a recording below.'
              : locale === 'vi'
                ? `Chưa thể mở micro (${reason}). Bạn vẫn có thể tải lên tệp ghi âm (.webm, .ogg, .wav, .mp3, .m4a) hoặc luyện qua bản chép lời.`
                : `Could not open microphone (${reason}). You can upload a recording (.webm, .ogg, .wav, .mp3, .m4a) or practice via transcript.`;
      setMediaErrorKind('other');
      setMediaError(msg);
      announceAssertive(msg);
    }
  };

  const handleCancelStartingRecording = () => {
    controllerRef.current?.cancelStartingOrRecording();
    announcePolite(
      locale === 'vi'
        ? 'Đã hủy yêu cầu mở micro.'
        : 'Cancelled pending microphone request.',
    );
  };

  const handleStopRecording = () => {
    controllerRef.current?.stop();
  };

  const handleDeleteRecording = () => {
    uploadTokenRef.current += 1;
    controllerRef.current?.clearRecording();
    setRecordingSeconds(0);
    setAssessment(null);
    announcePolite(
      locale === 'vi'
        ? 'Đã xóa bản thu trên thiết bị. Âm thanh chưa được gửi đi.'
        : 'Removed local recording. No audio was transmitted.',
    );
  };

  const handleAudioFileUpload = async (
    e: React.ChangeEvent<HTMLInputElement>,
  ) => {
    const file = e.target.files?.[0];
    setMediaError(null);
    setMediaErrorKind(null);
    if (!file) return;

    const myUploadToken = ++uploadTokenRef.current;

    const headerBytes =
      file.size > 0
        ? new Uint8Array(await file.slice(0, 16).arrayBuffer())
        : new Uint8Array(0);
    if (!mountedRef.current || myUploadToken !== uploadTokenRef.current) return;

    const check = validateAudioUploadMetadataAndHeader({
      fileName: file.name,
      mimeType: file.type,
      byteSize: file.size,
      headerBytes,
    });

    if (!check.ok) {
      controllerRef.current?.replaceWithUploadedBlob(null, true);
      const msg =
        check.reasonCode === 'empty_file'
          ? locale === 'vi'
            ? 'Tệp âm thanh đang rỗng (0 byte). Bạn vui lòng chọn một tệp ghi âm có nội dung.'
            : 'The selected audio file is empty (0 bytes). Please choose a valid recording.'
          : check.reasonCode === 'disallowed_mime'
            ? locale === 'vi'
              ? `Định dạng tệp "${file.name}" chưa được hỗ trợ. Vui lòng chọn tệp âm thanh .webm, .ogg, .wav, .mp3 hoặc .m4a.`
              : `"${file.name}" is not a supported audio format. Please choose a .webm, .ogg, .wav, .mp3, or .m4a file.`
            : locale === 'vi'
              ? `Tệp "${file.name}" không phải bản ghi âm hợp lệ nên chưa thể nạp để chấm Phát âm. Vui lòng chọn tệp âm thanh thật.`
              : `"${file.name}" could not be verified as a genuine audio file. Please choose an authentic audio recording.`;
      setMediaErrorKind('other');
      setMediaError(msg);
      announceAssertive(msg);
      return;
    }

    const decodable = await probeBrowserAudioDecode(file);
    if (!mountedRef.current || myUploadToken !== uploadTokenRef.current) return;

    if (!decodable) {
      controllerRef.current?.replaceWithUploadedBlob(null, true);
      const msg =
        locale === 'vi'
          ? `Trình duyệt không phát được tệp "${file.name}". Vui lòng chọn một tệp ghi âm không bị lỗi.`
          : `Your browser could not play "${file.name}". Please select an undamaged audio recording.`;
      setMediaErrorKind('other');
      setMediaError(msg);
      announceAssertive(msg);
      return;
    }

    controllerRef.current?.replaceWithUploadedBlob(file);
    setRecordingSeconds(Math.max(2, Math.round(file.size / 16000)));
    announcePolite(
      locale === 'vi'
        ? `Đã nạp tệp âm thanh ${file.name}. Tệp chỉ lưu trên thiết bị cho tới khi bạn bấm gửi.`
        : `Loaded audio file ${file.name}. Audio stays on this device until you submit.`,
    );
  };

  const handleEvaluateSpeaking = (e: React.FormEvent) => {
    e.preventDefault();
    setStatusMessage(null);

    if (transcript.trim().length < 5) {
      const msg =
        locale === 'vi'
          ? 'Vui lòng nhập nội dung chép lời (transcript) của lượt nói để đối chiếu trích dẫn nguyên văn cho tiêu chí FC, LR và GRA.'
          : 'Please enter your spoken transcript so FC, LR, and GRA quotes can be verified verbatim.';
      setTranscriptErr(msg);
      transcriptRef.current?.focus();
      announceAssertive(msg);
      return;
    }
    setTranscriptErr(null);

    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      const msg =
        locale === 'vi'
          ? 'Thiết bị đang ngoại tuyến. Bản thu và bản chép lời vẫn được giữ an toàn trên trình duyệt để bạn gửi lại khi có mạng.'
          : 'Your browser is offline. Your recording and transcript remain safe locally until you reconnect.';
      setStatusMessage(msg);
      announceAssertive(msg);
      return;
    }

    if (
      adapterMode === 'live' &&
      (!speakingCap || speakingCap.status === 'unavailable')
    ) {
      const msg =
        locale === 'vi'
          ? `Dịch vụ chấm Speaking trực tiếp hiện chưa mở trên máy chủ (${speakingCap?.reason ?? 'API offline'}). Bản thu cục bộ của bạn vẫn được giữ nguyên.`
          : `Live Speaking scoring is currently unavailable on the server (${speakingCap?.reason ?? 'API offline'}). Your local recording remains intact.`;
      setStatusMessage(msg);
      announceAssertive(msg);
      return;
    }

    if (fixtureEngine) {
      const userId = session?.user.user_id ?? 'guest_device_only';
      const result = fixtureEngine.synthesizeSpeakingPracticeResult({
        userId,
        transcript,
        hasVerifiedAudioBlob: Boolean(audioBlob),
        durationMs: Math.max(1500, recordingSeconds * 1000),
        mode,
      });
      setAssessment(result);
      if (session) {
        draftStore.appendUserHistory(session.user.user_id, {
          assessmentId: result.assessment_id,
          submissionId: result.submission_id,
          jobId: 'speaking-local-fixture',
          skill: 'speaking',
          task: part,
          mode,
          protocol: result.versions.protocol ?? `sw-speaking-${mode}-v1`,
          promptTitle:
            locale === 'vi' ? activePrompt.titleVi : activePrompt.titleEn,
          rawPrompt: activePrompt.promptEn,
          rawAnswer: transcript,
          overallEstimate: result.overall_estimate,
          quality: result.quality,
          createdAtIso: new Date().toISOString(),
        });
      }
      announcePolite(
        locale === 'vi'
          ? 'Đã hoàn tất nhận xét lượt nói theo các tiêu chí khả dụng.'
          : 'Speaking feedback is ready for the available criteria.',
      );
    }
  };

  const partTargetSeconds = part === 'part1' ? 30 : part === 'part2' ? 120 : 60;
  const durationProgressPct = Math.min(
    100,
    Math.round((recordingSeconds / partTargetSeconds) * 100),
  );
  const isSubmitPrimaryReady =
    !isLiveSpeakingUnavailable &&
    cloudAudioConsent &&
    (transcript.trim().length >= 5 || Boolean(audioBlob));

  const recorderStateInfo = useMemo(() => {
    if (recorderState === 'recording') {
      return {
        badgeClass: 'status-badge status-badge--danger',
        label: locale === 'vi' ? 'Đang thu âm' : 'Recording',
      };
    }
    if (recorderState === 'starting') {
      return {
        badgeClass: 'status-badge status-badge--warning',
        label: locale === 'vi' ? 'Đang xin quyền Micro...' : 'Requesting mic...',
      };
    }
    if (recorderState === 'recorded') {
      return {
        badgeClass: 'status-badge status-badge--calibrated',
        label: locale === 'vi' ? 'Đã lưu bản thu cục bộ' : 'Local audio ready',
      };
    }
    return {
      badgeClass: 'status-badge status-badge--neutral',
      label: locale === 'vi' ? 'Sẵn sàng thu' : 'Ready to record',
    };
  }, [locale, recorderState]);

  const partFormatBadge =
    part === 'part1'
      ? locale === 'vi'
        ? 'Part 1 · Phỏng vấn ngắn (4-5 phút)'
        : 'Part 1 · Interview (4-5m)'
      : part === 'part2'
        ? locale === 'vi'
          ? 'Part 2 · Cue Card (1p chuẩn bị · 1-2p nói)'
          : 'Part 2 · Cue Card (1m prep · 1-2m talk)'
        : locale === 'vi'
          ? 'Part 3 · Thảo luận sâu (4-5 phút)'
          : 'Part 3 · Discussion (4-5m)';

  return (
    <div
      className="stack-md"
      data-testid="speaking-desk"
      data-mic-tracks-state={activeTrackCount > 0 ? 'active' : 'inactive'}
    >
      {/* Compact Studio Top Bar: Single H1 + Mode Segmented Pills + Single-Row Horizontal Part 1|2|3 */}
      <header className="stack-sm">
        <div className="row-between">
          <h1>
            {locale === 'vi'
              ? 'Phòng luyện IELTS Speaking'
              : 'IELTS Speaking Studio'}
          </h1>

          <fieldset aria-describedby={`${baseId}-spk-mode-micro`}>
            <legend className="sr-only">
              {locale === 'vi' ? 'Chế độ luyện Speaking' : 'Speaking practice mode'}
            </legend>
            <div className="segmented-track">
              <label className="segmented-choice">
                <input
                  type="radio"
                  name="speaking_mode"
                  value="daily"
                  checked={mode === 'daily'}
                  onChange={() => setMode('daily')}
                  aria-describedby={`${baseId}-spk-mode-micro`}
                  data-testid="speaking-mode-daily"
                />
                <span>{locale === 'vi' ? 'Luyện tập' : 'Daily'}</span>
              </label>
              <label className="segmented-choice">
                <input
                  type="radio"
                  name="speaking_mode"
                  value="mock"
                  checked={mode === 'mock'}
                  onChange={() => setMode('mock')}
                  aria-describedby={`${baseId}-spk-mode-micro`}
                  data-testid="speaking-mode-mock"
                />
                <span>{locale === 'vi' ? 'Thi thử' : 'Mock'}</span>
              </label>
            </div>
            <span id={`${baseId}-spk-mode-micro`} className="sr-only">
              {locale === 'vi'
                ? 'Chế độ Thi thử ẩn toàn bộ gợi ý trả lời và giữ tiêu chuẩn đánh giá nghiêm ngặt.'
                : 'Mock mode hides tactical hints and preserves strict exam conditions.'}
            </span>
          </fieldset>
        </div>

        {/* Single-row horizontal Part 1 | Part 2 | Part 3 segmented bar (stays 1 row on 390px mobile, wraps cleanly <= 340px / 200% zoom) */}
        <fieldset
          style={{ width: '100%', maxWidth: '30rem' }}
          aria-describedby={`${baseId}-part-micro`}
        >
          <legend className="sr-only">
            {locale === 'vi' ? 'Chọn phần thi Speaking' : 'Select Speaking part'}
          </legend>
          <div className="segmented-track segmented-track--three">
            {(['part1', 'part2', 'part3'] as const).map((p) => (
              <label
                key={p}
                className="segmented-choice"
                style={{ padding: '0.375rem 0.5rem' }}
              >
                <input
                  type="radio"
                  name="speaking_part"
                  value={p}
                  checked={part === p}
                  onChange={() => {
                    setPart(p);
                    setSelectedPromptId(null);
                    setPrepRemainingSec(60);
                    setPrepRunning(false);
                    setAssessment(null);
                    setStatusMessage(null);
                  }}
                  aria-describedby={`${baseId}-part-micro`}
                  data-testid={`speaking-radio-${p}`}
                />
                <span>
                  {p === 'part1'
                    ? 'Part 1'
                    : p === 'part2'
                      ? 'Part 2'
                      : 'Part 3'}
                </span>
              </label>
            ))}
          </div>
          <span id={`${baseId}-part-micro`} className="sr-only">
            {locale === 'vi'
              ? 'Chuyển giữa Part 1, Part 2 và Part 3; micro không bao giờ tự động bật khi chuyển phần.'
              : 'Switch between Part 1, Part 2, and Part 3; switching parts never activates your microphone automatically.'}
          </span>
        </fieldset>
      </header>

      {/* Honest Capability Notice (calm --status-info-* / --status-success-* banner, zero JSON jargon) */}
      <div
        className={
          azureReady
            ? 'callout-banner callout-banner--success'
            : 'callout-banner callout-banner--info'
        }
        style={{ padding: 'var(--space-3) var(--space-4)' }}
        data-testid="speaking-pronunciation-policy"
      >
        <div
          className="row-wrap"
          style={{ gap: 'var(--space-2)', alignItems: 'flex-start' }}
        >
          {azureReady ? <IconCheck size={18} /> : <IconInfo size={18} />}
          <p
            style={{
              flex: '1 1 10rem',
              minInlineSize: 0,
              fontSize: 'var(--text-caption)',
            }}
          >
            {azureReady
              ? locale === 'vi'
                ? 'Đã kết nối Azure Speech cá nhân: hệ thống đánh giá đủ 4 tiêu chí gồm Trôi chảy (FC), Từ vựng (LR), Ngữ pháp (GRA) và Phát âm (P) khi nộp kèm bản thu âm.'
                : 'Personal Azure Speech connected: feedback covers Fluency (FC), Vocabulary (LR), Grammar (GRA), and acoustic Pronunciation (P) when verified audio is attached.'
              : locale === 'vi'
                ? 'Phạm vi đánh giá trung thực: Hệ thống nhận xét chi tiết Độ trôi chảy (FC), Từ vựng (LR) và Ngữ pháp (GRA) qua lời nói; tiêu chí Phát âm (P) được để trống trung thực khi chưa bật kết nối âm thanh Azure Speech trong Cài đặt.'
                : 'Honest scoring scope: Feedback evaluates Fluency & Coherence (FC), Lexical Resource (LR), and Grammar (GRA) from your response, while Pronunciation (P) stays honestly unscored until personal Azure Speech audio is connected in Settings.'}
          </p>
        </div>
      </div>

      {isLiveSpeakingUnavailable && (
        <div
          className="callout-banner callout-banner--warning stack-sm"
          role="status"
          data-testid="speaking-capability-blocked-alert"
        >
          <div
            className="row-wrap"
            style={{ gap: 'var(--space-2)', alignItems: 'flex-start' }}
          >
            <IconAlert size={18} />
            <p
              style={{
                flex: '1 1 10rem',
                minInlineSize: 0,
                fontSize: 'var(--text-body)',
              }}
            >
              <strong>
                {locale === 'vi'
                  ? 'Chấm điểm Speaking trực tuyến đang tạm khóa trên máy chủ: '
                  : 'Live server Speaking evaluation is currently gated: '}
              </strong>
              {speakingCap?.reason ??
                (locale === 'vi'
                  ? 'Tính năng đang đóng trong phiên bản máy chủ hiện tại.'
                  : 'This capability is gated in the active server configuration.')}{' '}
              {locale === 'vi'
                ? 'Bạn vẫn có thể bấm giờ chuẩn bị Part 2 (01:00), thu âm thử và tự nghe lại ngay trên thiết bị.'
                : 'You can still practice Part 1-3 prompts, run the 01:00 Part 2 prep timer, and review local recordings privately on this device.'}
            </p>
          </div>
          <div>
            <Link
              href="/writing/task2"
              className="btn btn-secondary btn-sm"
              aria-describedby={`${baseId}-spk-live-next-micro`}
              data-testid="speaking-blocked-writing-link"
            >
              {locale === 'vi'
                ? 'Mở bàn chấm Writing Task 2 đang hoạt động'
                : 'Open active Writing Task 2 studio'}
            </Link>
            <span id={`${baseId}-spk-live-next-micro`} className="sr-only">
              {locale === 'vi'
                ? 'Chuyển sang bàn luyện Writing Task 2 đang hỗ trợ chấm đủ 4 tiêu chí.'
                : 'Navigate to Writing Task 2 where 4-criterion scoring is active.'}
            </span>
          </div>
        </div>
      )}

      {mode === 'mock' && capabilities !== null && !speakingMockReady && (
        <div
          className="callout-banner callout-banner--warning"
          style={{ padding: 'var(--space-3) var(--space-4)' }}
          role="status"
          data-testid="speaking-mock-capability-alert"
        >
          <div
            className="row-wrap"
            style={{ gap: 'var(--space-2)', alignItems: 'flex-start' }}
          >
            <IconAlert size={18} />
            <p
              style={{
                flex: '1 1 10rem',
                minInlineSize: 0,
                fontSize: 'var(--text-caption)',
              }}
            >
              <strong>
                {locale === 'vi'
                  ? 'Lưu ý chế độ Thi thử Speaking: '
                  : 'Speaking Mock readiness note: '}
              </strong>
              {speakingCap?.reason ??
                (locale === 'vi'
                  ? 'Chưa kết nối Azure Speech cá nhân nên bài luyện sẽ nhận xét FC, LR, GRA và chủ động để trống Phát âm cùng điểm tổng hợp thay vì chấm đủ 4 tiêu chí thi thử.'
                  : 'Without personal Azure Speech audio connected, feedback evaluates FC, LR, and GRA while keeping Pronunciation and the overall band unscored.')}
            </p>
          </div>
        </div>
      )}

      {/* Two-Column Low-Anxiety Speaking Studio */}
      <div className="speaking-two-col">
        {/* Left Column: Cotton-Parchment Prompt & Cue Card Folio */}
        <section
          className="prompt-folio stack-md"
          aria-labelledby={`${baseId}-cue-h`}
        >
          <div className="stack-xs">
            <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
              <span className="status-badge status-badge--spruce">
                {partFormatBadge}
              </span>
              <span className="status-badge status-badge--neutral">
                {activePrompt.topicTag}
              </span>
            </div>
            <h2 id={`${baseId}-cue-h`}>
              {locale === 'vi' ? activePrompt.titleVi : activePrompt.titleEn}
            </h2>
          </div>

          {/* Clean Source Serif 4 English Prompt / Cue Card */}
          <div
            className="sheet-card folio-accent-rule stack-sm"
            style={{
              backgroundColor: 'var(--bg-surface)',
              padding: 'var(--space-4)',
            }}
            lang="en"
          >
            <p
              className="font-serif"
              style={{
                fontSize: 'var(--text-prose)',
                fontWeight: parsedPrompt.cueBullets.length > 0 ? 600 : 400,
                lineHeight: 1.65,
                color: 'var(--fg-primary)',
              }}
            >
              {parsedPrompt.leadText}
            </p>

            {parsedPrompt.cueBullets.length > 0 && (
              <div className="stack-xs">
                <p
                  className="font-serif"
                  style={{
                    fontSize: 'var(--text-body)',
                    fontWeight: 600,
                    color: 'var(--fg-secondary)',
                  }}
                >
                  You should say:
                </p>
                <ul
                  className="font-serif stack-xs"
                  style={{
                    paddingInlineStart: 'var(--space-5)',
                    fontSize: 'var(--text-prose)',
                    lineHeight: 1.65,
                    color: 'var(--fg-primary)',
                  }}
                >
                  {parsedPrompt.cueBullets.map((cue) => (
                    <li key={cue}>{cue}</li>
                  ))}
                </ul>
              </div>
            )}

            {parsedPrompt.numberedQuestions.length > 0 && (
              <ol
                className="font-serif stack-sm"
                style={{
                  paddingInlineStart: 'var(--space-5)',
                  fontSize: 'var(--text-prose)',
                  lineHeight: 1.65,
                  color: 'var(--fg-primary)',
                }}
              >
                {parsedPrompt.numberedQuestions.map((q) => (
                  <li key={q}>{q}</li>
                ))}
              </ol>
            )}

            <small
              style={{
                fontSize: 'var(--text-micro)',
                color: 'var(--fg-muted)',
              }}
            >
              {activePrompt.sourceLabel}
            </small>
          </div>

          {mode !== 'mock' && (
            <div
              className="stack-xs"
              style={{
                padding: 'var(--space-3) var(--space-4)',
                borderRadius: 'var(--radius-control)',
                backgroundColor: 'var(--accent-soft)',
                border: '1px solid var(--accent-soft-border)',
                color: 'var(--fg-primary)',
              }}
              data-testid="speaking-guidance-hint"
            >
              <strong
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 'var(--space-2)',
                  fontSize: 'var(--text-caption)',
                  color: 'var(--accent-ink)',
                }}
              >
                <IconInfo size={16} />
                <span>
                  {locale === 'vi' ? 'Gợi ý luyện tập' : 'Practice tip'}
                </span>
              </strong>
              <p style={{ fontSize: 'var(--text-caption)' }}>
                {locale === 'vi'
                  ? activePrompt.guidanceVi
                  : activePrompt.guidanceEn}
              </p>
            </div>
          )}

          {part === 'part2' && (
            <div
              className="stack-sm"
              style={{
                paddingBlockStart: 'var(--space-3)',
                borderBlockStart: '1px solid var(--border-subtle)',
              }}
              data-testid="part2-prep-box"
            >
              <div className="row-between">
                <div
                  className="row-wrap"
                  style={{ gap: 'var(--space-2)', alignItems: 'center' }}
                >
                  <IconClock size={18} />
                  <span
                    style={{
                      fontSize: 'var(--text-subhead)',
                      fontWeight: 600,
                    }}
                  >
                    {locale === 'vi'
                      ? 'Chuẩn bị Part 2:'
                      : 'Part 2 prep timer:'}
                  </span>
                  <span
                    className="status-badge status-badge--spruce tabular-nums"
                    style={{ fontSize: 'var(--text-subhead)' }}
                    data-testid="part2-prep-timer"
                  >
                    {formatMinutesSeconds(prepRemainingSec)}
                  </span>
                </div>

                <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
                  <button
                    type="button"
                    className={
                      prepRunning
                        ? 'btn btn-soft btn-sm'
                        : 'btn btn-secondary btn-sm'
                    }
                    onClick={() => setPrepRunning((r) => !r)}
                    aria-describedby={`${baseId}-prep-btn-micro`}
                    data-testid="part2-prep-toggle"
                  >
                    {prepRunning
                      ? locale === 'vi'
                        ? 'Tạm dừng'
                        : 'Pause timer'
                      : locale === 'vi'
                        ? 'Đếm 1 phút chuẩn bị'
                        : 'Start 1m prep'}
                  </button>
                  <span id={`${baseId}-prep-btn-micro`} className="sr-only">
                    {locale === 'vi'
                      ? 'Đếm ngược 60 giây chuẩn bị dàn ý trước khi nói 1 đến 2 phút.'
                      : 'Counts down 60 seconds for keyword planning before your 1 to 2 minute talk.'}
                  </span>

                  {!prepRunning && prepRemainingSec < 60 && (
                    <>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        onClick={() => setPrepRemainingSec(60)}
                        aria-describedby={`${baseId}-prep-reset-micro`}
                      >
                        <IconRefresh size={15} />
                        <span>{locale === 'vi' ? 'Đặt lại' : 'Reset'}</span>
                      </button>
                      <span
                        id={`${baseId}-prep-reset-micro`}
                        className="sr-only"
                      >
                        {locale === 'vi'
                          ? 'Đặt lại đồng hồ chuẩn bị về 01:00.'
                          : 'Resets the preparation countdown back to 01:00.'}
                      </span>
                    </>
                  )}
                </div>
              </div>

              <div className="field-group">
                <label htmlFor={`${baseId}-p2-notes`} className="field-label">
                  {locale === 'vi'
                    ? 'Sổ nháp từ khóa 1 phút (lưu cục bộ, không tính điểm)'
                    : '1-minute keyword scratchpad (local only, unscored)'}
                </label>
                <textarea
                  id={`${baseId}-p2-notes`}
                  rows={part2NoteRows}
                  placeholder={
                    locale === 'vi'
                      ? 'Gạch nhanh các từ khóa, mốc thời gian hoặc ví dụ chính...'
                      : 'Jot down brief keywords, structure cues, or a quick example...'
                  }
                  value={part2Notes}
                  onChange={(e) => setPart2Notes(e.target.value)}
                  aria-invalid="false"
                  aria-describedby={`${baseId}-p2-notes-micro`}
                  data-testid="part2-notes-textarea"
                />
                <span id={`${baseId}-p2-notes-micro`} className="field-hint">
                  {locale === 'vi'
                    ? 'Chỉ hiển thị riêng trên bàn học của bạn như giấy nháp phòng thi.'
                    : 'Kept privately on your study desk just like exam scratch paper.'}
                </span>
              </div>
            </div>
          )}
        </section>

        {/* Right Column: Honest Recording Booth (Zero Fake Waveforms) & Transcript Form */}
        <div className="stack-md">
          <section
            className="sheet-card stack-md"
            aria-labelledby={`${baseId}-rec-heading`}
          >
            <div className="row-between">
              <h2
                id={`${baseId}-rec-heading`}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 'var(--space-2)',
                }}
              >
                <IconMic size={18} />
                <span>
                  {locale === 'vi'
                    ? 'Phòng thu âm giọng nói'
                    : 'Voice Recording Booth'}
                </span>
              </h2>
              <span
                className={
                  activeTrackCount > 0
                    ? 'status-badge status-badge--danger tabular-nums'
                    : 'status-badge status-badge--neutral tabular-nums'
                }
              >
                {activeTrackCount > 0
                  ? locale === 'vi'
                    ? 'Micro đang mở ('
                    : 'Mic active ('
                  : locale === 'vi'
                    ? 'Micro đang tắt ('
                    : 'Mic off ('}
                <strong data-testid="mic-track-count">{activeTrackCount}</strong>
                )
              </span>
            </div>

            {/* Calm Status Bar + Static Milestone Progress (Zero fake animated waveforms) */}
            <div
              className="stack-xs"
              style={{
                padding: 'var(--space-3) var(--space-4)',
                borderRadius: 'var(--radius-control)',
                backgroundColor: 'var(--bg-parchment)',
                border: '1px solid var(--border-subtle)',
              }}
              role="status"
              data-testid="recorder-state-readout"
            >
              <div className="row-between">
                <span className={recorderStateInfo.badgeClass}>
                  {recorderStateInfo.label}
                </span>
                <strong
                  className="tabular-nums"
                  style={{
                    fontSize: '1.375rem',
                    fontWeight: 700,
                    color: 'var(--fg-primary)',
                  }}
                  data-testid="recording-timer"
                >
                  {formatMinutesSeconds(recordingSeconds)}
                </strong>
              </div>

              <div
                className="word-progress-track"
                style={{ width: '100%', marginBlock: 'var(--space-1)' }}
                aria-hidden="true"
              >
                <div
                  className="word-progress-fill"
                  style={{ width: `${durationProgressPct}%` }}
                />
              </div>

              <small data-testid="speaking-part-target-window">
                {part === 'part1'
                  ? locale === 'vi'
                    ? 'Nhịp trả lời gợi ý Part 1: 20-30 giây mỗi câu hỏi'
                    : 'Part 1 target: 20-30s per question (4-5m total)'
                  : part === 'part2'
                    ? locale === 'vi'
                      ? 'Nhịp trả lời gợi ý Part 2: nói liên tục 01:00 - 02:00'
                      : 'Part 2 target: 01:00-02:00 continuous talk'
                    : locale === 'vi'
                      ? 'Nhịp trả lời gợi ý Part 3: 45-60 giây mỗi luận điểm'
                      : 'Part 3 target: 45-60s discussion turn (4-5m total)'}
              </small>
            </div>

            {/* Tactile Recording Action Buttons */}
            <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
              {recorderState !== 'recording' ? (
                <>
                  <button
                    type="button"
                    className={
                      audioBlob ? 'btn btn-secondary' : 'btn btn-primary'
                    }
                    disabled={recorderState === 'starting'}
                    onClick={() => void handleStartRecording()}
                    aria-describedby={`${baseId}-start-rec-micro`}
                    data-testid="start-recording-button"
                  >
                    <IconMic size={17} />
                    <span>
                      {audioBlob
                        ? locale === 'vi'
                          ? 'Thu âm lại'
                          : 'Record again'
                        : locale === 'vi'
                          ? 'Bắt đầu thu âm'
                          : 'Start recording'}
                    </span>
                  </button>
                  <span id={`${baseId}-start-rec-micro`} className="sr-only">
                    {locale === 'vi'
                      ? 'Chỉ mở micro sau khi bạn bấm nút này và không bao giờ tự động gửi bản thu đi.'
                      : 'Requests microphone access only on click and never uploads automatically.'}
                  </span>
                </>
              ) : (
                <>
                  <button
                    type="button"
                    className="btn btn-danger"
                    onClick={handleStopRecording}
                    aria-describedby={`${baseId}-stop-rec-micro`}
                    data-testid="stop-recording-button"
                  >
                    <IconMicOff size={17} />
                    <span>
                      {locale === 'vi'
                        ? 'Dừng thu & ngắt Micro'
                        : 'Stop & release mic'}
                    </span>
                  </button>
                  <span id={`${baseId}-stop-rec-micro`} className="sr-only">
                    {locale === 'vi'
                      ? 'Dừng ghi âm và giải phóng phần cứng micro ngay lập tức.'
                      : 'Stops recording and releases microphone hardware immediately.'}
                  </span>
                </>
              )}

              {recorderState === 'starting' && (
                <>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={handleCancelStartingRecording}
                    aria-describedby={`${baseId}-cancel-rec-micro`}
                    data-testid="cancel-starting-recording-button"
                  >
                    {locale === 'vi' ? 'Hủy mở Micro' : 'Cancel request'}
                  </button>
                  <span id={`${baseId}-cancel-rec-micro`} className="sr-only">
                    {locale === 'vi'
                      ? 'Hủy yêu cầu cấp quyền micro và đóng mọi luồng âm thanh đến muộn.'
                      : 'Cancels the pending microphone request and stops any late audio stream.'}
                  </span>
                </>
              )}

              {audioBlob && (
                <>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={handleDeleteRecording}
                    aria-describedby={`${baseId}-del-rec-micro`}
                    data-testid="delete-recording-button"
                  >
                    {locale === 'vi' ? 'Xóa bản thu' : 'Delete audio'}
                  </button>
                  <span id={`${baseId}-del-rec-micro`} className="sr-only">
                    {locale === 'vi'
                      ? 'Xóa bản thu hiện tại khỏi bộ nhớ trình duyệt.'
                      : 'Clears the recorded audio from browser memory.'}
                  </span>
                </>
              )}
            </div>

            {audioUrl && (
              <div
                className="parchment-card stack-xs"
                style={{ padding: 'var(--space-3) var(--space-4)' }}
                data-testid="audio-playback-panel"
              >
                <label htmlFor={`${baseId}-playback`} className="field-label">
                  {locale === 'vi'
                    ? `Nghe lại bản thu trên thiết bị (${audioSourceKind === 'upload' ? 'Tệp tải lên' : 'Micro'})`
                    : `Review local audio (${audioSourceKind === 'upload' ? 'Uploaded file' : 'Microphone'})`}
                </label>
                <audio
                  id={`${baseId}-playback`}
                  controls
                  src={audioUrl}
                  aria-describedby={`${baseId}-playback-micro`}
                />
                <span id={`${baseId}-playback-micro`} className="field-hint">
                  {locale === 'vi'
                    ? 'Kiểm tra âm thanh rõ ràng trước khi gửi phân tích.'
                    : 'Check clarity locally before submitting for feedback.'}
                </span>
              </div>
            )}

            {/* Calm 2-step NotAllowedError permission recovery guide or clean media error */}
            {mediaError &&
              (mediaErrorKind === 'permission_denied' ? (
                <div
                  id={`${baseId}-media-err`}
                  className="callout-banner callout-banner--warning stack-xs"
                  role="alert"
                  data-testid="speaking-media-error"
                >
                  <strong
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 'var(--space-2)',
                    }}
                  >
                    <IconMicOff size={17} />
                    <span>
                      {locale === 'vi'
                        ? 'Cách khắc phục quyền Micro trong 2 bước'
                        : '2-step microphone permission recovery'}
                    </span>
                  </strong>
                  <ol
                    className="stack-xs"
                    style={{
                      paddingInlineStart: 'var(--space-5)',
                      fontSize: 'var(--text-caption)',
                    }}
                  >
                    <li>
                      {locale === 'vi'
                        ? 'Bấm biểu tượng ổ khóa / cài đặt trang trên thanh địa chỉ trình duyệt, chọn Cho phép Micro rồi bấm Bắt đầu thu âm lại.'
                        : 'Click the site settings icon in your browser address bar, allow Microphone access, and click Start recording again.'}
                    </li>
                    <li>
                      {locale === 'vi'
                        ? 'Hoặc chọn một tệp ghi âm có sẵn (.webm, .ogg, .wav, .mp3, .m4a) ngay ở mục tải tệp bên dưới.'
                        : 'Or upload an existing audio recording (.webm, .ogg, .wav, .mp3, .m4a) using the file picker below.'}
                    </li>
                  </ol>
                </div>
              ) : (
                <div
                  id={`${baseId}-media-err`}
                  className="field-error"
                  role="alert"
                  data-testid="speaking-media-error"
                >
                  <IconAlert size={16} />
                  <span>{mediaError}</span>
                </div>
              ))}

            {/* Clean Fallback Audio Upload */}
            <div
              className="field-group"
              style={{
                paddingBlockStart: 'var(--space-3)',
                borderBlockStart: '1px solid var(--border-hairline)',
              }}
            >
              <label
                htmlFor={`${baseId}-audio-upload`}
                className="field-label"
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 'var(--space-2)',
                }}
              >
                <IconUpload size={16} />
                <span>
                  {locale === 'vi'
                    ? 'Hoặc chọn tệp ghi âm có sẵn'
                    : 'Or upload an existing audio file'}
                </span>
              </label>
              <input
                id={`${baseId}-audio-upload`}
                type="file"
                accept="audio/webm,audio/ogg,audio/wav,audio/mpeg,audio/mp4,.webm,.ogg,.wav,.mp3,.m4a"
                aria-invalid={mediaError ? 'true' : 'false'}
                aria-describedby={
                  mediaError
                    ? `${baseId}-upload-micro ${baseId}-media-err`
                    : `${baseId}-upload-micro`
                }
                onChange={(e) => void handleAudioFileUpload(e)}
                data-testid="speaking-audio-upload"
              />
              <span id={`${baseId}-upload-micro`} className="field-hint">
                {locale === 'vi'
                  ? 'Hỗ trợ định dạng .webm, .ogg, .wav, .mp3, .m4a thu sẵn trên điện thoại hoặc máy tính.'
                  : 'Supports .webm, .ogg, .wav, .mp3, or .m4a recordings from your phone or computer.'}
              </span>
            </div>
          </section>

          {/* Verbatim Transcript & Primary Spruce Submit Form */}
          <form
            onSubmit={handleEvaluateSpeaking}
            noValidate
            className="sheet-card stack-md"
          >
            <div className="field-group">
              <div className="row-between">
                <label htmlFor={`${baseId}-transcript`} className="field-label">
                  {locale === 'vi'
                    ? 'Bản chép lời lượt nói (Transcript) *'
                    : 'Verbatim spoken transcript *'}
                </label>
                <span
                  className="status-badge status-badge--neutral tabular-nums"
                  data-testid="speaking-transcript-word-count"
                >
                  {locale === 'vi'
                    ? `${transcriptWordCount} từ`
                    : `${transcriptWordCount} words`}
                </span>
              </div>
              <textarea
                ref={transcriptRef}
                id={`${baseId}-transcript`}
                lang="en"
                rows={5}
                required
                placeholder={
                  locale === 'vi'
                    ? 'Nhập hoặc dán nguyên văn lời trả lời tiếng Anh của bạn để hệ thống đối chiếu trích dẫn...'
                    : 'Type or paste your exact spoken English response for verbatim rubric verification...'
                }
                value={transcript}
                aria-invalid={transcriptErr ? 'true' : 'false'}
                aria-describedby={
                  transcriptErr
                    ? `${baseId}-tr-micro ${baseId}-tr-err`
                    : `${baseId}-tr-micro`
                }
                onChange={(e) => {
                  setTranscript(e.target.value);
                  if (transcriptErr && e.target.value.trim().length >= 5) {
                    setTranscriptErr(null);
                  }
                }}
                onBlur={() => {
                  if (transcript.length > 0 && transcript.trim().length < 5) {
                    setTranscriptErr(
                      locale === 'vi'
                        ? 'Bản chép lời cần ít nhất 5 ký tự để đối chiếu trích dẫn.'
                        : 'Transcript must contain at least 5 characters for quote verification.',
                    );
                  }
                }}
                data-testid="speaking-transcript-textarea"
              />
              <span id={`${baseId}-tr-micro`} className="field-hint">
                {locale === 'vi'
                  ? 'Dùng để đối chiếu nguyên văn tiêu chí Trôi chảy (FC), Từ vựng (LR) và Ngữ pháp (GRA); không suy đoán Phát âm từ văn bản.'
                  : 'Used to verify Fluency (FC), Vocabulary (LR), and Grammar (GRA) quotes verbatim; Pronunciation is never guessed from text.'}
              </span>
              {transcriptErr && (
                <span id={`${baseId}-tr-err`} className="field-error">
                  <IconAlert size={16} />
                  <span>{transcriptErr}</span>
                </span>
              )}
            </div>

            <div className="field-group">
              <label className="choice-item" htmlFor={`${baseId}-spk-consent`}>
                <input
                  id={`${baseId}-spk-consent`}
                  type="checkbox"
                  disabled={sessionLoading}
                  checked={cloudAudioConsent}
                  onChange={(e) => setDefaultCloudConsent(e.target.checked)}
                  aria-describedby={`${baseId}-spk-consent-micro`}
                  data-testid="speaking-consent-checkbox"
                />
                <span>
                  {locale === 'vi'
                    ? 'Tôi đồng ý gửi lượt trả lời này tới dịch vụ phân tích khi bấm nút nộp bên dưới.'
                    : 'I agree to send this response for rubric evaluation when I click submit below.'}
                </span>
              </label>
              <span id={`${baseId}-spk-consent-micro`} className="field-hint">
                {azureReady
                  ? locale === 'vi'
                    ? 'Phiên này sử dụng kết nối Azure Speech cá nhân của bạn cho tiêu chí Phát âm.'
                    : 'Uses your connected personal Azure Speech key for acoustic Pronunciation.'
                  : locale === 'vi'
                    ? 'Không phát sinh phút chấm âm thanh Azure Speech khi chưa bật kết nối.'
                    : 'Uses zero Azure Speech minutes while Azure audio scoring is disconnected.'}
              </span>
            </div>

            {statusMessage && (
              <div
                className="callout-banner callout-banner--warning"
                role="alert"
                data-testid="speaking-status-banner"
              >
                <div
                  className="row-wrap"
                  style={{ gap: 'var(--space-2)', alignItems: 'flex-start' }}
                >
                  <IconAlert size={18} />
                  <span>{statusMessage}</span>
                </div>
              </div>
            )}

            <div>
              <button
                type="submit"
                className={
                  isSubmitPrimaryReady ? 'btn btn-primary' : 'btn btn-secondary'
                }
                style={{ width: '100%' }}
                disabled={isLiveSpeakingUnavailable}
                aria-describedby={`${baseId}-spk-submit-micro`}
                data-testid="submit-speaking-button"
              >
                {locale === 'vi'
                  ? 'Phân tích lượt nói'
                  : 'Analyze speaking response'}
              </button>
              <span id={`${baseId}-spk-submit-micro`} className="sr-only">
                {isLiveSpeakingUnavailable
                  ? locale === 'vi'
                    ? 'Đang tạm khóa nút gửi do máy chủ trực tiếp chưa mở luồng chấm Speaking; phần thu âm cục bộ vẫn hoạt động bình thường.'
                    : 'Disabled while live server Speaking evaluation is gated; local recording and playback remain active.'
                  : locale === 'vi'
                    ? 'Gửi bản trả lời để nhận nhận xét theo các tiêu chí hiện khả dụng.'
                    : 'Submits your response for feedback across available Speaking criteria.'}
              </span>
            </div>
          </form>
        </div>
      </div>

      {assessment && (
        <AssessmentCritiqueSheet
          originalText={transcript}
          assessment={assessment}
          audioObjectUrl={audioUrl}
          onPracticeAgain={() => {
            transcriptRef.current?.focus();
            if (typeof transcriptRef.current?.scrollIntoView === 'function') {
              const reduced =
                typeof window !== 'undefined' &&
                typeof window.matchMedia === 'function' &&
                window.matchMedia('(prefers-reduced-motion: reduce)').matches;
              transcriptRef.current.scrollIntoView({
                behavior: reduced ? 'auto' : 'smooth',
                block: 'nearest',
              });
            }
          }}
        />
      )}
    </div>
  );
}
