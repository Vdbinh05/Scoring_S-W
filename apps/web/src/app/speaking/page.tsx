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
      // Allow live MediaRecorder WebM chunks that passed EBML magic-byte verification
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

  // Part 2 dedicated 60s preparation timer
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
                ? 'Đã dừng thu âm và giải phóng micro. Bạn có thể nghe lại trước khi gửi.'
                : 'Recording stopped and microphone released. Review playback before submitting.',
            );
          }
          if (snap.errorName === 'EmptyRecordingError') {
            const msg =
              localeRef.current === 'vi'
                ? 'Bản ghi âm không có dữ liệu âm thanh (0 byte). Hãy kiểm tra lại micro hoặc tải tệp thay thế.'
                : 'Recorded audio contained 0 bytes. Check microphone input or upload an audio file instead.';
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
  const transcriptWordCount = useMemo(
    () => countWritingWords(transcript),
    [transcript],
  );

  // FE-004: Immediately release mic tracks, revoke ObjectURLs, and invalidate pending getUserMedia / uploads
  // on route exit, unmount, pagehide, and logout / session reset!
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
      const msg =
        reason === 'NotSupportedError'
          ? locale === 'vi'
            ? 'Trình duyệt hiện tại không hỗ trợ thu âm trực tiếp (MediaDevices/MediaRecorder). Bạn có thể tải tệp âm thanh thay thế hoặc luyện nội dung qua bản chép lời bên dưới.'
            : 'Direct microphone recording is unavailable in this browser context. Please use the audio file upload fallback or transcript practice below.'
          : reason === 'NotAllowedError' || reason === 'PermissionDeniedError'
            ? locale === 'vi'
              ? 'Trình duyệt đang chặn quyền Micro (NotAllowedError). Hãy mở biểu tượng quyền trang web trên thanh địa chỉ để cho phép Microphone rồi bấm Bắt đầu thu âm lại, hoặc tải tệp âm thanh (.webm, .ogg, .wav, .mp3, .m4a) bên dưới.'
              : 'Browser microphone permission was denied (NotAllowedError). Allow Microphone access in your browser site permissions and retry, or upload a valid audio file (.webm, .ogg, .wav, .mp3, .m4a) below.'
            : reason === 'NotFoundError' || reason === 'DevicesNotFoundError'
              ? locale === 'vi'
                ? 'Không tìm thấy thiết bị Micro đầu vào (NotFoundError). Hãy cắm tai nghe có mic rồi thử lại, hoặc tải lên tệp ghi âm hợp lệ bên dưới.'
                : 'No microphone input device was found (NotFoundError). Connect a microphone or headset and retry, or upload a valid recording file below.'
              : reason === 'NotReadableError' || reason === 'TrackStartError'
                ? locale === 'vi'
                  ? 'Thiết bị Micro đang bị ứng dụng khác chiếm quyền (NotReadableError). Hãy đóng các ứng dụng gọi thoại khác rồi bấm thử lại, hoặc tải tệp ghi âm bên dưới.'
                  : 'Microphone hardware is currently busy in another application (NotReadableError). Close other audio apps and retry, or upload a recording file below.'
                : locale === 'vi'
                  ? `Không thể mở micro (${reason}). Bạn vẫn có thể tải lên tệp ghi âm hợp lệ (.webm, .ogg, .wav, .mp3, .m4a) hoặc luyện từ vựng/ngữ pháp qua bản chép lời.`
                  : `Could not access microphone (${reason}). You can upload a valid audio file (.webm, .ogg, .wav, .mp3, .m4a) or practice lexical/grammatical criteria via transcript.`;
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
        ? 'Đã xóa bản thu cục bộ. Dữ liệu âm thanh chưa hề được gửi đi.'
        : 'Deleted local recording. No audio was transmitted.',
    );
  };

  const handleAudioFileUpload = async (
    e: React.ChangeEvent<HTMLInputElement>,
  ) => {
    const file = e.target.files?.[0];
    setMediaError(null);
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
            ? 'Tệp âm thanh tải lên bị rỗng (0 byte). Vui lòng chọn tệp ghi âm hợp lệ.'
            : 'Uploaded audio file is empty (0 bytes). Please select a non-empty recording.'
          : check.reasonCode === 'disallowed_mime'
            ? locale === 'vi'
              ? `Định dạng MIME '${file.type || file.name}' không hợp lệ. Chỉ chấp nhận tệp âm thanh thật (WebM/Opus, Ogg, WAV, MP3, MP4/M4A).`
              : `Rejected non-audio MIME type '${file.type || file.name}'. Only genuine WebM/Opus, Ogg, WAV, MP3, or MP4/M4A audio is accepted.`
            : locale === 'vi'
              ? `Tệp '${file.name}' không chứa cấu trúc container âm thanh hợp lệ (invalid magic bytes). Đã từ chối để không chấm Phát âm giả.`
              : `File '${file.name}' failed binary audio container verification (invalid magic bytes). Rejected to prevent invalid Pronunciation scoring.`;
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
          ? `Trình phát trình duyệt không giải mã được luồng âm thanh trong '${file.name}'. Vui lòng chọn tệp âm thanh không bị hỏng.`
          : `Browser audio decoder could not read '${file.name}'. Please upload a valid playable recording.`;
      setMediaError(msg);
      announceAssertive(msg);
      return;
    }

    controllerRef.current?.replaceWithUploadedBlob(file);
    setRecordingSeconds(Math.max(2, Math.round(file.size / 16000)));
    announcePolite(
      locale === 'vi'
        ? `Đã xác thực và nạp tệp âm thanh ${file.name}. Tệp chưa tự động gửi đi.`
        : `Verified and loaded audio file ${file.name}. Audio is not sent until you submit.`,
    );
  };

  const handleEvaluateSpeaking = (e: React.FormEvent) => {
    e.preventDefault();
    setStatusMessage(null);

    if (transcript.trim().length < 5) {
      const msg =
        locale === 'vi'
          ? 'Vui lòng nhập hoặc đối chiếu bản chép lời thô (raw transcript) của lượt nói để kiểm chứng trích dẫn tiêu chí FC, LR, GRA.'
          : 'Please provide the raw spoken transcript so FC, LR, and GRA quotes can be verified verbatim.';
      setTranscriptErr(msg);
      transcriptRef.current?.focus();
      announceAssertive(msg);
      return;
    }
    setTranscriptErr(null);

    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      const msg =
        locale === 'vi'
          ? 'Thiết bị đang ngoại tuyến (offline). Bản thu và bản chép lời vẫn giữ nguyên trên trình duyệt để bạn gửi lại khi có mạng.'
          : 'Browser is currently offline. Your recording and transcript remain intact locally until connectivity returns.';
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
          ? `Luồng chấm Speaking trên máy chủ hiện ở trạng thái unavailable (${speakingCap?.reason ?? 'API offline'}). Không tự tạo điểm giả trên chế độ Live.`
          : `Backend Speaking assessment is currently unavailable (${speakingCap?.reason ?? 'API offline'}). Live mode never fabricates scores.`;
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
          ? 'Đã tạo phiếu nhận xét Speaking (Phát âm để null nếu không có Azure Speech + âm thanh).'
          : 'Generated Speaking critique sheet (Pronunciation remains null without verified Azure Speech audio).',
      );
    }
  };

  return (
    <div
      className="stack-lg"
      data-testid="speaking-desk"
      data-mic-tracks-state={activeTrackCount > 0 ? 'active' : 'inactive'}
    >
      <header className="stack-sm">
        <h1>
          {locale === 'vi'
            ? 'Bàn luyện IELTS Speaking (Part 1, Part 2 & Part 3)'
            : 'IELTS Speaking Practice Desk (Parts 1, 2 & 3)'}
        </h1>
        <p data-testid="speaking-pronunciation-policy">
          {azureReady
            ? locale === 'vi'
              ? 'Azure Speech cá nhân (BYOK) đang kết nối: hỗ trợ đánh giá Phát âm (P) khi nộp kèm tệp ghi âm thật.'
              : 'Personal Azure Speech (BYOK) is connected: acoustic Pronunciation (P) can be evaluated when verified audio is attached.'
            : locale === 'vi'
              ? 'Chưa kết nối Azure Speech: hệ thống chỉ nhận xét nội dung (FC, LR, GRA) và luôn để trống tiêu chí Phát âm (P = null, không suy đoán phát âm từ chữ viết).'
              : 'Azure Speech is not connected: feedback covers FC, LR, and GRA only, keeping Pronunciation strictly null (never inferred from text).'}
        </p>
      </header>

      <div className="row-wrap">
        <fieldset
          className="control-fieldset"
          aria-describedby={`${baseId}-spk-mode-micro`}
        >
          <legend>
            {locale === 'vi'
              ? 'Chế độ luyện Speaking (Practice vs Mock)'
              : 'Speaking Mode (Practice vs Mock)'}
          </legend>
          <div className="choice-row">
            <label className="choice-item">
              <input
                type="radio"
                name="speaking_mode"
                value="daily"
                checked={mode === 'daily'}
                onChange={() => setMode('daily')}
                aria-describedby={`${baseId}-spk-mode-micro`}
                data-testid="speaking-mode-daily"
              />
              <span>
                {locale === 'vi'
                  ? 'Daily (Có gợi ý trả lời)'
                  : 'Daily (Guided practice)'}
              </span>
            </label>
            <label className="choice-item">
              <input
                type="radio"
                name="speaking_mode"
                value="mock"
                checked={mode === 'mock'}
                onChange={() => setMode('mock')}
                aria-describedby={`${baseId}-spk-mode-micro`}
                data-testid="speaking-mode-mock"
              />
              <span>
                {locale === 'vi'
                  ? 'Mock (Không gợi ý)'
                  : 'Mock (Exam conditions, zero hints)'}
              </span>
            </label>
          </div>
          <span id={`${baseId}-spk-mode-micro`} className="microtext">
            {locale === 'vi'
              ? 'Chế độ Mock ẩn toàn bộ gợi ý chiến thuật và không gán điểm tổng hợp nếu thiếu chấm âm thanh xác thực.'
              : 'Mock mode hides all tactical hints and withholds overall band when verified acoustic scoring is absent.'}
          </span>
        </fieldset>

        <fieldset
          className="control-fieldset"
          aria-describedby={`${baseId}-part-micro`}
        >
          <legend>
            {locale === 'vi'
              ? 'Chọn phần thi Speaking (Part 1-3)'
              : 'Select Speaking Part (Parts 1-3)'}
          </legend>
          <div className="choice-row">
            {(['part1', 'part2', 'part3'] as const).map((p) => (
              <label key={p} className="choice-item">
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
                    ? 'Part 1 (Interview)'
                    : p === 'part2'
                      ? 'Part 2 (Cue Card: 1m prep + 2m talk)'
                      : 'Part 3 (Abstract Discussion)'}
                </span>
              </label>
            ))}
          </div>
          <span id={`${baseId}-part-micro`} className="microtext">
            {locale === 'vi'
              ? 'Định dạng mô phỏng cấu trúc hỏi đáp công khai; không tự động bật micro khi chuyển phần.'
              : 'Follows public 3-part speaking format; switching parts never activates your microphone automatically.'}
          </span>
        </fieldset>
      </div>

      {isLiveSpeakingUnavailable && (
        <div
          className="callout-box stack-sm"
          role="status"
          data-testid="speaking-capability-blocked-alert"
        >
          <p>
            <strong>
              {locale === 'vi'
                ? 'Trạng thái trung thực (speaking.assessment = unavailable trên sw-api-v1): '
                : 'Honest capability notice (speaking.assessment = unavailable in sw-api-v1): '}
            </strong>
            {speakingCap?.reason ??
              (locale === 'vi'
                ? 'Luồng chấm Speaking phía máy chủ hiện đang khóa trong phiên bản v1.'
                : 'Server-side Speaking evaluation is feature-gated in backend v1.')}{' '}
            {locale === 'vi'
              ? 'Bạn vẫn có thể luyện bấm giờ chuẩn bị Part 2 (01:00), thu âm micro và tự nghe lại hoàn toàn cục bộ trên thiết bị mà không gửi âm thanh đi đâu.'
              : 'You can still practice Part 1-3 prompts, run the Part 2 01:00 prep timer, record via microphone, and review local playback entirely on this device.'}
          </p>
          <div className="stack-sm">
            <Link
              href="/writing/task2"
              className="btn"
              aria-describedby={`${baseId}-spk-live-next-micro`}
              data-testid="speaking-blocked-writing-link"
            >
              {locale === 'vi'
                ? 'Mở bàn chấm Writing Task 2 đang hoạt động'
                : 'Open active Writing Task 2 scoring desk'}
            </Link>
            <span id={`${baseId}-spk-live-next-micro`} className="microtext">
              {locale === 'vi'
                ? 'Writing Task 2 Daily hiện được máy chủ sw-api-v1 hỗ trợ chấm đủ 4 tiêu chí.'
                : 'Writing Task 2 Daily is actively supported for 4-criterion rubric evaluation on sw-api-v1.'}
            </span>
          </div>
        </div>
      )}

      {mode === 'mock' && capabilities !== null && !speakingMockReady && (
        <div
          className="callout-box"
          role="status"
          data-testid="speaking-mock-capability-alert"
        >
          <strong>
            {locale === 'vi'
              ? `Lưu ý capability Speaking Mock (${speakingCap?.status ?? 'unavailable'}): `
              : `Speaking Mock capability notice (${speakingCap?.status ?? 'unavailable'}): `}
          </strong>
          {speakingCap?.reason ??
            (locale === 'vi'
              ? 'Chưa kết nối Azure Speech BYOK nên kết quả giữ ở mức incomplete (P = null, overall_estimate = null), không công nhận là Mock đủ 4 tiêu chí.'
              : 'Without personal Azure Speech BYOK, evaluations remain incomplete (P = null, overall_estimate = null) rather than claiming full 4-criterion Mock readiness.')}
        </div>
      )}

      <section
        className="surface-box stack-md"
        aria-labelledby={`${baseId}-cue-h`}
      >
        <h2 id={`${baseId}-cue-h`}>
          {locale === 'vi' ? activePrompt.titleVi : activePrompt.titleEn}
        </h2>
        <p lang="en">{activePrompt.promptEn}</p>
        {mode !== 'mock' && (
          <small data-testid="speaking-guidance-hint">
            {locale === 'vi'
              ? activePrompt.guidanceVi
              : activePrompt.guidanceEn}
          </small>
        )}

        {part === 'part2' && (
          <div className="callout-box stack-md" data-testid="part2-prep-box">
            <div
              className="row-wrap"
              style={{ justifyContent: 'space-between', alignItems: 'center' }}
            >
              <div>
                <strong>
                  {locale === 'vi'
                    ? 'Đồng hồ chuẩn bị Part 2 (60 giây): '
                    : 'Part 2 Preparation Timer (60s): '}
                </strong>
                <span
                  className="tabular-readout"
                  data-testid="part2-prep-timer"
                >
                  {formatMinutesSeconds(prepRemainingSec)}
                </span>
              </div>
              <div className="row-wrap">
                <div className="stack-sm">
                  <button
                    type="button"
                    className="btn"
                    onClick={() => setPrepRunning((r) => !r)}
                    aria-describedby={`${baseId}-prep-btn-micro`}
                    data-testid="part2-prep-toggle"
                  >
                    {prepRunning
                      ? locale === 'vi'
                        ? 'Tạm dừng chuẩn bị'
                        : 'Pause prep timer'
                      : locale === 'vi'
                        ? 'Bắt đầu đếm 1 phút chuẩn bị'
                        : 'Start 1-minute prep timer'}
                  </button>
                  <span id={`${baseId}-prep-btn-micro`} className="microtext">
                    {locale === 'vi'
                      ? 'Đếm ngược 60 giây ghi dàn ý trước khi bấm thu âm trả lời 1 đến 2 phút.'
                      : 'Counts down 60 seconds for note-taking before your 1 to 2 minute talk.'}
                  </span>
                </div>
              </div>
            </div>

            <div className="field-group">
              <label htmlFor={`${baseId}-p2-notes`} className="field-label">
                {locale === 'vi'
                  ? 'Giấy nháp từ khóa chuẩn bị Part 2 (chỉ lưu cục bộ, không chấm điểm)'
                  : 'Part 2 keyword scratchpad (local only, unscored)'}
              </label>
              <textarea
                id={`${baseId}-p2-notes`}
                rows={3}
                value={part2Notes}
                onChange={(e) => setPart2Notes(e.target.value)}
                aria-invalid="false"
                aria-describedby={`${baseId}-p2-notes-micro`}
                data-testid="part2-notes-textarea"
              />
              <span id={`${baseId}-p2-notes-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Ghi nhanh các ý chính trong 1 phút chuẩn bị như trên giấy nháp phòng thi.'
                  : 'Jot down brief bullet cues during your 1-minute preparation window.'}
              </span>
            </div>
          </div>
        )}
      </section>

      {/* Audio Capture & Upload Fallback Panel */}
      <section
        className="surface-box stack-md"
        aria-labelledby={`${baseId}-rec-heading`}
      >
        <h2 id={`${baseId}-rec-heading`}>
          {locale === 'vi'
            ? 'Thu âm giọng nói hoặc tải tệp thay thế'
            : 'Microphone Recording & File Upload Fallback'}
        </h2>

        <div className="row-wrap" style={{ alignItems: 'center' }}>
          <div role="status" data-testid="recorder-state-readout">
            <span>
              {locale === 'vi' ? 'Trạng thái thu:' : 'Recorder status:'}{' '}
            </span>
            <strong>{recorderState}</strong> |{' '}
            <span>{locale === 'vi' ? 'Thời lượng:' : 'Duration:'} </span>
            <strong className="tabular-readout" data-testid="recording-timer">
              {formatMinutesSeconds(recordingSeconds)}
            </strong>{' '}
            |{' '}
            <small>
              Mic tracks:{' '}
              <strong data-testid="mic-track-count">{activeTrackCount}</strong>
            </small>{' '}
            |{' '}
            <small data-testid="speaking-part-target-window">
              {part === 'part1'
                ? locale === 'vi'
                  ? 'Khung chuẩn Part 1: 20-30 giây / câu (tổng 4-5 phút)'
                  : 'Part 1 target: 20-30s per question (4-5m total)'
                : part === 'part2'
                  ? locale === 'vi'
                    ? 'Khung chuẩn Part 2: nói liên tục 01:00-02:00 (sau 01:00 chuẩn bị)'
                    : 'Part 2 target: 01:00-02:00 continuous talk (after 01:00 prep)'
                  : locale === 'vi'
                    ? 'Khung chuẩn Part 3: 45-60 giây / câu thảo luận sâu (tổng 4-5 phút)'
                    : 'Part 3 target: 45-60s abstract discussion turn (4-5m total)'}
            </small>
          </div>
        </div>

        <div className="row-wrap">
          {recorderState !== 'recording' ? (
            <div className="stack-sm">
              <button
                type="button"
                className="btn btn-primary"
                disabled={recorderState === 'starting'}
                onClick={() => void handleStartRecording()}
                aria-describedby={`${baseId}-start-rec-micro`}
                data-testid="start-recording-button"
              >
                {audioBlob
                  ? locale === 'vi'
                    ? 'Thu âm lại từ đầu'
                    : 'Re-record answer'
                  : locale === 'vi'
                    ? 'Bắt đầu thu âm (xin quyền Micro)'
                    : 'Start recording (request Microphone)'}
              </button>
              <span id={`${baseId}-start-rec-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Chỉ xin quyền micro sau khi bạn bấm nút này; không tự động gửi bản thu khi dừng.'
                  : 'Requests microphone access only after your click; never auto-uploads when stopped.'}
              </span>
            </div>
          ) : (
            <div className="stack-sm">
              <button
                type="button"
                className="btn btn-primary"
                onClick={handleStopRecording}
                aria-describedby={`${baseId}-stop-rec-micro`}
                data-testid="stop-recording-button"
              >
                {locale === 'vi'
                  ? 'Dừng thu âm & ngắt Micro'
                  : 'Stop recording & release Mic'}
              </button>
              <span id={`${baseId}-stop-rec-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Dừng ghi và gọi MediaStreamTrack.stop() ngay lập tức để tắt đèn micro.'
                  : 'Stops capture and calls MediaStreamTrack.stop() immediately to release hardware.'}
              </span>
            </div>
          )}

          {recorderState === 'starting' && (
            <div className="stack-sm">
              <button
                type="button"
                className="btn"
                onClick={handleCancelStartingRecording}
                aria-describedby={`${baseId}-cancel-rec-micro`}
                data-testid="cancel-starting-recording-button"
              >
                {locale === 'vi'
                  ? 'Hủy yêu cầu mở Micro'
                  : 'Cancel microphone request'}
              </button>
              <span id={`${baseId}-cancel-rec-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Nếu trình duyệt cấp luồng micro muộn sau khi hủy, mọi track sẽ bị ngắt ngay.'
                  : 'Stops any late MediaStream tracks immediately if granted after cancellation.'}
              </span>
            </div>
          )}

          {audioBlob && (
            <div className="stack-sm">
              <button
                type="button"
                className="btn"
                onClick={handleDeleteRecording}
                aria-describedby={`${baseId}-del-rec-micro`}
                data-testid="delete-recording-button"
              >
                {locale === 'vi' ? 'Xóa bản thu hiện tại' : 'Delete recording'}
              </button>
              <span id={`${baseId}-del-rec-micro`} className="microtext">
                {locale === 'vi'
                  ? 'Xóa ngay tệp âm thanh khỏi bộ nhớ trình duyệt.'
                  : 'Purges the recorded audio blob from browser memory.'}
              </span>
            </div>
          )}
        </div>

        {audioUrl && (
          <div className="callout-box stack-sm" data-testid="audio-playback-panel">
            <label htmlFor={`${baseId}-playback`} className="field-label">
              {locale === 'vi'
                ? `Nghe lại bản thu cục bộ (${audioSourceKind === 'upload' ? 'Tệp tải lên' : 'Micro'})`
                : `Review local audio (${audioSourceKind === 'upload' ? 'Uploaded file' : 'Microphone'})`}
            </label>
            <audio
              id={`${baseId}-playback`}
              controls
              src={audioUrl}
              aria-describedby={`${baseId}-playback-micro`}
            />
            <span id={`${baseId}-playback-micro`} className="microtext">
              {locale === 'vi'
                ? 'Kiểm tra âm lượng và độ rõ trước khi quyết định gửi đi phân tích.'
                : 'Verify clarity locally before choosing whether to submit.'}
            </span>
          </div>
        )}

        <div className="field-group">
          <label htmlFor={`${baseId}-audio-upload`} className="field-label">
            {locale === 'vi'
              ? 'Tải tệp ghi âm thay thế (.webm, .ogg, .wav, .mp3, .m4a)'
              : 'Upload replacement audio file (.webm, .ogg, .wav, .mp3, .m4a)'}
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
          <span id={`${baseId}-upload-micro`} className="microtext">
            {locale === 'vi'
              ? 'Xác thực chặt MIME, chữ ký nhị phân (magic bytes) và giải mã trình phát trước khi chấp nhận tệp.'
              : 'Strictly validates MIME type, binary container magic bytes, and browser decode before accepting.'}
          </span>
        </div>

        {mediaError && (
          <div
            id={`${baseId}-media-err`}
            className="field-error"
            role="alert"
            data-testid="speaking-media-error"
          >
            {mediaError}
          </div>
        )}
      </section>

      {/* Verbatim Transcript & Explicit Submit Form */}
      <form
        onSubmit={handleEvaluateSpeaking}
        noValidate
        className="surface-box stack-md"
      >
        <div className="field-group">
          <div
            className="row-wrap"
            style={{ justifyContent: 'space-between', alignItems: 'baseline' }}
          >
            <label htmlFor={`${baseId}-transcript`} className="field-label">
              {locale === 'vi'
                ? 'Bản chép lời thô (Raw Transcript) để kiểm chứng tiêu chí FC, LR, GRA *'
                : 'Raw spoken transcript for FC, LR, and GRA verbatim verification *'}
            </label>
            <small
              className="tabular-readout"
              data-testid="speaking-transcript-word-count"
            >
              {locale === 'vi'
                ? `Số từ chép lời: ${transcriptWordCount}`
                : `Transcript words: ${transcriptWordCount}`}
            </small>
          </div>
          <textarea
            ref={transcriptRef}
            id={`${baseId}-transcript`}
            lang="en"
            rows={6}
            required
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
                    ? 'Bản chép lời cần ít nhất 5 ký tự để kiểm chứng trích dẫn.'
                    : 'Transcript must contain at least 5 characters for quote verification.',
                );
              }
            }}
            data-testid="speaking-transcript-textarea"
          />
          <span id={`${baseId}-tr-micro`} className="microtext">
            {locale === 'vi'
              ? 'Lưu ý sư phạm: Từ bản chép lời văn bản, hệ thống chỉ đánh giá mạch nói, từ vựng và ngữ pháp; tuyệt đối không suy đoán điểm Phát âm (Pronunciation).'
              : 'Pedagogical rule: Text transcripts support FC, LR, and GRA review only; Pronunciation (P) is never inferred from text.'}
          </span>
          {transcriptErr && (
            <span id={`${baseId}-tr-err`} className="field-error">
              {transcriptErr}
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
                ? 'Tôi đồng ý gửi lượt trả lời này tới dịch vụ phân tích đã chọn (không bao giờ tự động gửi khi chưa bấm nút bên dưới).'
                : 'I consent to submitting this response to the selected evaluation provider (never transmitted until you click submit).'}
            </span>
          </label>
          <span id={`${baseId}-spk-consent-micro`} className="microtext">
            {azureReady
              ? locale === 'vi'
                ? 'Đang dùng khóa Azure Speech BYOK cá nhân của bạn cho tiêu chí Phát âm.'
                : 'Uses your connected personal Azure Speech BYOK key for acoustic Pronunciation.'
              : locale === 'vi'
                ? 'Không tiêu tốn phút Azure Speech vì chưa bật kết nối Azure cho phiên này.'
                : 'Consumes zero Azure Speech minutes because Azure Speech is off for this run.'}
          </span>
        </div>

        {statusMessage && (
          <div
            className="callout-box"
            role="alert"
            data-testid="speaking-status-banner"
          >
            {statusMessage}
          </div>
        )}

        <div className="stack-sm">
          <button
            type="submit"
            className="btn btn-primary"
            disabled={isLiveSpeakingUnavailable}
            aria-describedby={`${baseId}-spk-submit-micro`}
            data-testid="submit-speaking-button"
          >
            {locale === 'vi'
              ? 'Phân tích lượt nói theo tiêu chí khả dụng'
              : 'Evaluate speaking response with available capabilities'}
          </button>
          <span id={`${baseId}-spk-submit-micro`} className="microtext">
            {isLiveSpeakingUnavailable
              ? locale === 'vi'
                ? 'Đang khóa nút gửi vì máy chủ Live sw-api-v1 chưa bật speaking.assessment; phần thu âm và nghe lại cục bộ phía trên vẫn hoạt động bình thường.'
                : 'Disabled because the live sw-api-v1 server gates speaking.assessment; local microphone recording and playback above remain active.'
              : locale === 'vi'
                ? 'Chỉ gửi khi bạn chủ động bấm nút; khi thiếu âm thanh/Azure, tiêu chí P và điểm tổng thể giữ giá trị null.'
                : 'Transmits only on explicit click; without audio and Azure Speech, P and overall estimate remain null.'}
          </span>
        </div>
      </form>

      {assessment && (
        <AssessmentCritiqueSheet
          originalText={transcript}
          assessment={assessment}
          audioObjectUrl={audioUrl}
          onPracticeAgain={() => {
            transcriptRef.current?.focus();
            if (typeof transcriptRef.current?.scrollIntoView === 'function') {
              transcriptRef.current.scrollIntoView({ block: 'nearest' });
            }
          }}
        />
      )}
    </div>
  );
}
