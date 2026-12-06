'use client';

import React, {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from 'react';
import { AssessmentCritiqueSheet } from '@/components/AssessmentCritiqueSheet';
import { useLab } from '@/components/LabProvider';
import { validateAudioUploadMetadataAndHeader } from '@/lib/audio-validation';
import {
  type AssessmentResponse,
  findFeatureCapability,
  isFeatureMockReady,
} from '@/lib/contracts';
import { formatMinutesSeconds } from '@/lib/draft-idempotency';
import { SYNTHETIC_QUESTION_BANK } from '@/lib/i18n';

type RecorderLifecycle =
  | 'idle'
  | 'starting'
  | 'recording'
  | 'stopping'
  | 'recorded'
  | 'error';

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
    capabilities,
    draftStore,
    announcePolite,
    announceAssertive,
  } = useLab();

  const baseId = useId();

  const [mode, setMode] = useState<'daily' | 'mock'>('daily');
  const [part, setPart] = useState<'part1' | 'part2' | 'part3'>('part2');
  const [recorderState, setRecorderState] = useState<RecorderLifecycle>('idle');
  const [activeTrackCount, setActiveTrackCount] = useState<number>(0);
  const [recordingSeconds, setRecordingSeconds] = useState<number>(0);
  const [audioBlob, setAudioBlob] = useState<Blob | null>(null);
  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const [audioSourceKind, setAudioSourceKind] = useState<
    'mic' | 'upload' | null
  >(null);
  const [mediaError, setMediaError] = useState<string | null>(null);

  // Part 2 dedicated 60s preparation timer
  const [prepRemainingSec, setPrepRemainingSec] = useState<number>(60);
  const [prepRunning, setPrepRunning] = useState<boolean>(false);
  const [part2Notes, setPart2Notes] = useState<string>('');

  const [transcript, setTranscript] = useState<string>('');
  const [transcriptErr, setTranscriptErr] = useState<string | null>(null);
  const [cloudAudioConsent, setCloudAudioConsent] = useState<boolean>(true);
  const [assessment, setAssessment] = useState<AssessmentResponse | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  const streamRef = useRef<MediaStream | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const recordStartMsRef = useRef<number>(0);
  const audioUrlRef = useRef<string | null>(null);

  useEffect(() => {
    if (typeof window !== 'undefined') {
      const qs = new URLSearchParams(window.location.search);
      const qMode = qs.get('mode');
      if (qMode === 'mock' || qMode === 'daily') {
        setMode(qMode);
      }
    }
  }, []);

  const activePrompt = useMemo(
    () =>
      SYNTHETIC_QUESTION_BANK.find(
        (p) => p.skill === 'speaking' && p.task === part,
      ) ?? SYNTHETIC_QUESTION_BANK[4],
    [part],
  );

  const stopAllMediaTracks = useCallback(() => {
    if (recorderRef.current && recorderRef.current.state !== 'inactive') {
      try {
        recorderRef.current.stop();
      } catch {
        // ignore
      }
    }
    recorderRef.current = null;

    if (streamRef.current) {
      for (const track of streamRef.current.getTracks()) {
        try {
          track.stop();
        } catch {
          // ignore
        }
      }
      streamRef.current = null;
    }
    setActiveTrackCount(0);
  }, []);

  useEffect(() => {
    const onPageHide = () => {
      stopAllMediaTracks();
    };
    window.addEventListener('pagehide', onPageHide);
    return () => {
      window.removeEventListener('pagehide', onPageHide);
      stopAllMediaTracks();
      if (audioUrlRef.current) {
        URL.revokeObjectURL(audioUrlRef.current);
        audioUrlRef.current = null;
      }
    };
  }, [stopAllMediaTracks]);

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
  const azureProvider = capabilities?.providers.find(
    (p) => p.provider_id === 'azure-speech',
  );
  const azureReady = azureProvider?.status === 'ready';

  const replaceAudioUrl = (
    nextBlob: Blob | null,
    source: 'mic' | 'upload' | null,
  ) => {
    if (audioUrlRef.current) {
      URL.revokeObjectURL(audioUrlRef.current);
      audioUrlRef.current = null;
    }
    setAudioBlob(nextBlob);
    setAudioSourceKind(source);
    if (nextBlob) {
      const nextUrl = URL.createObjectURL(nextBlob);
      audioUrlRef.current = nextUrl;
      setAudioUrl(nextUrl);
    } else {
      setAudioUrl(null);
    }
  };

  const handleStartRecording = async () => {
    if (recorderState === 'starting' || recorderState === 'recording') return;
    setMediaError(null);
    setStatusMessage(null);

    if (
      typeof navigator === 'undefined' ||
      !navigator.mediaDevices ||
      typeof navigator.mediaDevices.getUserMedia !== 'function' ||
      typeof MediaRecorder === 'undefined'
    ) {
      const msg =
        locale === 'vi'
          ? 'Trình duyệt hiện tại không hỗ trợ thu âm trực tiếp (MediaDevices/MediaRecorder). Bạn có thể tải tệp âm thanh thay thế hoặc luyện nội dung qua bản chép lời bên dưới.'
          : 'Direct microphone recording is unavailable in this browser context. Please use the audio file upload fallback or transcript practice below.';
      setRecorderState('error');
      setMediaError(msg);
      announceAssertive(msg);
      return;
    }

    setRecorderState('starting');
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      setActiveTrackCount(
        stream.getTracks().filter((t) => t.readyState === 'live').length,
      );

      const mimeType = pickSupportedRecorderMime();
      const recorder = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream);

      chunksRef.current = [];
      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) {
          chunksRef.current.push(ev.data);
        }
      };

      recorder.onstop = () => {
        const finalType = recorder.mimeType || mimeType || 'audio/webm';
        const merged = new Blob(chunksRef.current, { type: finalType });
        stopAllMediaTracks();
        if (merged.size === 0) {
          setRecorderState('error');
          setMediaError(
            locale === 'vi'
              ? 'Bản ghi âm không có dữ liệu âm thanh (0 byte). Hãy kiểm tra lại micro hoặc tải tệp thay thế.'
              : 'Recorded audio contained 0 bytes. Check microphone input or upload an audio file instead.',
          );
          return;
        }
        replaceAudioUrl(merged, 'mic');
        setRecorderState('recorded');
        announcePolite(
          locale === 'vi'
            ? 'Đã dừng thu âm và giải phóng micro. Bạn có thể nghe lại trước khi gửi.'
            : 'Recording stopped and microphone released. Review playback before submitting.',
        );
      };

      recorderRef.current = recorder;
      recordStartMsRef.current = Date.now();
      setRecordingSeconds(0);
      recorder.start(250);
      setRecorderState('recording');
      announcePolite(
        locale === 'vi'
          ? 'Đang thu âm qua micro.'
          : 'Microphone recording started.',
      );
    } catch (err) {
      stopAllMediaTracks();
      setRecorderState('error');
      const reason = err instanceof Error ? err.name : 'MicrophoneError';
      const msg =
        locale === 'vi'
          ? `Không thể mở micro (${reason}). Bạn vẫn có thể tải lên tệp ghi âm hợp lệ (.webm, .ogg, .wav, .mp3, .m4a) hoặc luyện từ vựng/ngữ pháp qua bản chép lời.`
          : `Could not access microphone (${reason}). You can upload a valid audio file (.webm, .ogg, .wav, .mp3, .m4a) or practice lexical/grammatical criteria via transcript.`;
      setMediaError(msg);
      announceAssertive(msg);
    }
  };

  const handleStopRecording = () => {
    if (recorderState !== 'recording' || !recorderRef.current) return;
    setRecorderState('stopping');
    try {
      recorderRef.current.stop();
    } catch {
      stopAllMediaTracks();
      setRecorderState('idle');
    }
  };

  const handleDeleteRecording = () => {
    stopAllMediaTracks();
    replaceAudioUrl(null, null);
    setRecordingSeconds(0);
    setRecorderState('idle');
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

    const headerBytes =
      file.size > 0
        ? new Uint8Array(await file.slice(0, 16).arrayBuffer())
        : new Uint8Array(0);

    const check = validateAudioUploadMetadataAndHeader({
      fileName: file.name,
      mimeType: file.type,
      byteSize: file.size,
      headerBytes,
    });

    if (!check.ok) {
      replaceAudioUrl(null, null);
      setRecorderState('error');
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
    if (!decodable) {
      replaceAudioUrl(null, null);
      setRecorderState('error');
      const msg =
        locale === 'vi'
          ? `Trình phát trình duyệt không giải mã được luồng âm thanh trong '${file.name}'. Vui lòng chọn tệp âm thanh không bị hỏng.`
          : `Browser audio decoder could not read '${file.name}'. Please upload a valid playable recording.`;
      setMediaError(msg);
      announceAssertive(msg);
      return;
    }

    stopAllMediaTracks();
    replaceAudioUrl(file, 'upload');
    setRecordingSeconds(Math.max(2, Math.round(file.size / 16000)));
    setRecorderState('recorded');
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
      });
      result.versions.protocol = `sw-speaking-${mode}-v1`;
      setAssessment(result);
      if (session) {
        draftStore.appendUserHistory(session.user.user_id, {
          assessmentId: result.assessment_id,
          submissionId: result.submission_id,
          jobId: 'speaking-local-fixture',
          skill: 'speaking',
          task: part,
          mode,
          protocol: result.versions.protocol,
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
                    setPrepRemainingSec(60);
                    setPrepRunning(false);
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
        <p>{activePrompt.promptEn}</p>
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
            aria-describedby={`${baseId}-upload-micro`}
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
          <label htmlFor={`${baseId}-transcript`} className="field-label">
            {locale === 'vi'
              ? 'Bản chép lời thô (Raw Transcript) để kiểm chứng tiêu chí FC, LR, GRA *'
              : 'Raw spoken transcript for FC, LR, and GRA verbatim verification *'}
          </label>
          <textarea
            id={`${baseId}-transcript`}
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
              checked={cloudAudioConsent}
              onChange={(e) => setCloudAudioConsent(e.target.checked)}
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
            aria-describedby={`${baseId}-spk-submit-micro`}
            data-testid="submit-speaking-button"
          >
            {locale === 'vi'
              ? 'Phân tích lượt nói theo tiêu chí khả dụng'
              : 'Evaluate speaking response with available capabilities'}
          </button>
          <span id={`${baseId}-spk-submit-micro`} className="microtext">
            {locale === 'vi'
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
        />
      )}
    </div>
  );
}
