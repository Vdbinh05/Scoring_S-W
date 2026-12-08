/**
 * Bilingual Vietnamese / English UI copy and synthetic non-copyrighted practice prompts.
 * Zero em-dashes, zero 4-skill IELTS overall claims, zero guaranteed Azure quota claims.
 */

export type UiLocale = 'vi' | 'en';

export interface SyntheticPromptItem {
  id: string;
  skill: 'writing' | 'speaking';
  task: 'task1' | 'task2' | 'part1' | 'part2' | 'part3';
  module: 'academic' | 'general' | 'speaking';
  topicTag: string;
  titleVi: string;
  titleEn: string;
  promptEn: string;
  guidanceVi: string;
  guidanceEn: string;
  sourceLabel: string;
  licenseLabel: string;
}

export const SYNTHETIC_QUESTION_BANK: readonly SyntheticPromptItem[] = [
  {
    id: 'wt2-urban-transit-01',
    skill: 'writing',
    task: 'task2',
    module: 'academic',
    topicTag: 'Urban Planning & Environment',
    titleVi: 'Đầu tư giao thông công cộng so với mở rộng đường bộ',
    titleEn: 'Public Transit Expansion vs Road Widening',
    promptEn:
      '[Synthetic Practice Item] Many municipal governments allocate most transport funding to widening urban highways, whereas others argue that electrified rail and bus rapid transit deserve priority. Discuss both views and give your own opinion. Write at least 250 words.',
    guidanceVi:
      'Gợi ý cấu trúc (chỉ hiện ở chế độ Luyện tập): Nêu rõ quan điểm xuyên suốt, phân tích mặt lợi/hạn chế của hai hướng ngân sách và đưa ví dụ cụ thể.',
    guidanceEn:
      'Practice tip (hidden in Mock mode): State a clear position throughout, examine the trade-offs of both budget priorities, and support main claims with concrete examples.',
    sourceLabel: 'IELTS AI Lab Original Synthetic Item',
    licenseLabel: 'Internal Synthetic (CC0 / Safe for Cloud & Local Verification)',
  },
  {
    id: 'wt2-remote-work-02',
    skill: 'writing',
    task: 'task2',
    module: 'general',
    topicTag: 'Work & Society',
    titleVi: 'Làm việc từ xa và gắn kết cộng đồng địa phương',
    titleEn: 'Remote Work and Local Neighbourhood Cohesion',
    promptEn:
      '[Synthetic Practice Item] Full-time remote work allows employees to live far from business districts. To what extent do the benefits of this trend for local communities outweigh the drawbacks? Write at least 250 words.',
    guidanceVi:
      'Gợi ý cấu trúc (chỉ hiện ở chế độ Luyện tập): So sánh tác động kinh tế hộ gia đình với áp lực hạ tầng tại khu dân cư.',
    guidanceEn:
      'Practice tip (hidden in Mock mode): Weigh household flexibility and local spending against housing and infrastructure pressures.',
    sourceLabel: 'IELTS AI Lab Original Synthetic Item',
    licenseLabel: 'Internal Synthetic (CC0 / Safe for Cloud & Local Verification)',
  },
  {
    id: 'wt1-municipal-water-01',
    skill: 'writing',
    task: 'task1',
    module: 'academic',
    topicTag: 'Resource Consumption',
    titleVi: 'Biểu đồ lượng nước tiêu thụ theo ba nhóm ngành (Academic Task 1)',
    titleEn: 'Municipal Water Consumption Across Three Sectors (Academic Task 1)',
    promptEn:
      '[Synthetic Practice Item] The synthetic table and uploaded chart show annual municipal water usage (in million cubic metres) across Residential, Agricultural, and Industrial sectors in a coastal city between 2005 and 2025. Summarise the main features and make comparisons where relevant. Write at least 150 words.',
    guidanceVi:
      'Gợi ý cấu trúc (chỉ hiện ở chế độ Luyện tập): Viết đoạn Overview nêu xu hướng nổi bật nhất mà không đưa ý kiến cá nhân; đính kèm ảnh biểu đồ rõ nét để đối chiếu.',
    guidanceEn:
      'Practice tip (hidden in Mock mode): Include a clear Overview paragraph summarizing dominant trends without personal opinion, and attach a legible chart image.',
    sourceLabel: 'IELTS AI Lab Original Synthetic Item',
    licenseLabel: 'Internal Synthetic (CC0 / Safe for Cloud & Local Verification)',
  },
  {
    id: 'wt1-community-letter-02',
    skill: 'writing',
    task: 'task1',
    module: 'general',
    topicTag: 'Community Facilities',
    titleVi: 'Thư đề xuất mở rộng giờ mở cửa thư viện khu phố (General Task 1)',
    titleEn: 'Letter Proposing Extended Neighbourhood Library Hours (General Task 1)',
    promptEn:
      '[Synthetic Practice Item] Your local public library currently closes at 5:00 PM on weekdays. Write a letter to the library director explaining why evening hours would benefit adult learners, suggesting a practical schedule, and offering volunteer support. Write at least 150 words.',
    guidanceVi:
      'Gợi ý cấu trúc (chỉ hiện ở chế độ Luyện tập): Giữ văn phong trang trọng nhất quán và trả lời đủ ba gạch đầu dòng trong đề.',
    guidanceEn:
      'Practice tip (hidden in Mock mode): Maintain a consistent formal tone and address all three bullet points clearly.',
    sourceLabel: 'IELTS AI Lab Original Synthetic Item',
    licenseLabel: 'Internal Synthetic (CC0 / Safe for Cloud & Local Verification)',
  },
  {
    id: 'spk-p1-daily-routines-01',
    skill: 'speaking',
    task: 'part1',
    module: 'speaking',
    topicTag: 'Daily Routines & Study Space',
    titleVi: 'Speaking Part 1: Không gian tự học và thói quen đọc',
    titleEn: 'Speaking Part 1: Study Spaces and Reading Habits',
    promptEn:
      '[Synthetic Practice Item] Part 1 Questions: (1) Do you prefer studying in a quiet room or in a shared public space? (2) Has the way you read long articles changed in recent years? (3) What time of day helps you concentrate best?',
    guidanceVi:
      'Trả lời trực tiếp từng câu trong 20 đến 30 giây, mở rộng lý do ngắn gọn thay vì chỉ nói có hoặc không.',
    guidanceEn:
      'Answer each question directly in 20 to 30 seconds, adding a brief reason or example instead of one-word replies.',
    sourceLabel: 'IELTS AI Lab Original Synthetic Item',
    licenseLabel: 'Internal Synthetic (CC0 / Format inspired by public descriptor overview)',
  },
  {
    id: 'spk-p2-helpful-skill-02',
    skill: 'speaking',
    task: 'part2',
    module: 'speaking',
    topicTag: 'Practical Skills',
    titleVi: 'Speaking Part 2: Kỹ năng thực tế bạn tự học được',
    titleEn: 'Speaking Part 2: A Practical Skill You Taught Yourself',
    promptEn:
      '[Synthetic Practice Item] Cue Card (1 minute preparation, 1 to 2 minutes speaking): Describe a practical skill you learned outside formal classes. You should say: what the skill is, how you practiced it, what difficulty you encountered, and explain why this skill remains useful to you today.',
    guidanceVi:
      'Dùng 60 giây chuẩn bị để ghi từ khóa chính; nói liên tục từ 1 đến 2 phút trước khi dừng ghi âm.',
    guidanceEn:
      'Use the 60-second preparation timer to jot down key phrases, then speak continuously for 1 to 2 minutes before stopping.',
    sourceLabel: 'IELTS AI Lab Original Synthetic Item',
    licenseLabel: 'Internal Synthetic (CC0 / Format inspired by public descriptor overview)',
  },
  {
    id: 'spk-p3-lifelong-learning-03',
    skill: 'speaking',
    task: 'part3',
    module: 'speaking',
    topicTag: 'Adult Education',
    titleVi: 'Speaking Part 3: Đào tạo lại kỹ năng cho người đi làm',
    titleEn: 'Speaking Part 3: Workplace Retraining and Public Support',
    promptEn:
      '[Synthetic Practice Item] Part 3 Discussion: (1) Why do some adults hesitate to learn technical skills later in their careers? (2) Should employers or public institutions bear the primary cost of retraining workers? (3) How might automated tools change the way practical skills are evaluated?',
    guidanceVi:
      'Phát triển lập luận trừu tượng ở tầm xã hội, nêu nguyên nhân, hệ quả và ví dụ đối chiếu thay vì chỉ kể chuyện cá nhân.',
    guidanceEn:
      'Develop abstract societal arguments, explaining causes, consequences, and contrasting viewpoints rather than personal anecdotes alone.',
    sourceLabel: 'IELTS AI Lab Original Synthetic Item',
    licenseLabel: 'Internal Synthetic (CC0 / Format inspired by public descriptor overview)',
  },
] as const;

export function localizeApiErrorMessage(
  error: { category: string; code: string; message: string },
  locale: UiLocale,
): string {
  if (error.code === 'payload_too_large') {
    return locale === 'vi'
      ? 'Dung lượng bài nộp vượt quá giới hạn tối đa 128 KB của máy chủ (payload_too_large). Vui lòng rút gọn văn bản; bản nháp của bạn vẫn được giữ nguyên trên thiết bị.'
      : 'Submission exceeds the server 128 KB maximum body limit (payload_too_large). Please shorten your text; your local draft remains safely preserved on this device.';
  }
  if (error.category === 'network_unreachable') {
    return locale === 'vi'
      ? 'Không thể kết nối tới máy chủ chấm điểm. Bản nháp của bạn vẫn được lưu an toàn trên thiết bị.'
      : 'Unable to reach the scoring server. Your local draft remains safely stored on this device.';
  }
  if (error.category === 'invalid_json') {
    return locale === 'vi'
      ? 'Máy chủ phản hồi định dạng không hợp lệ (invalid JSON). Bản nháp vẫn an toàn trên thiết bị.'
      : 'Server returned an invalid JSON payload. Your local draft remains safe on this device.';
  }
  if (error.category === 'unauthorized') {
    return locale === 'vi'
      ? 'Phiên đăng nhập chưa xác thực hoặc đã hết hạn (401). Bản nháp của bạn vẫn giữ nguyên trên thiết bị.'
      : 'Session is unauthenticated or expired (401). Your local draft remains preserved on this device.';
  }
  if (error.category === 'rate_limited') {
    return locale === 'vi'
      ? 'Tạm chạm giới hạn tần suất (429). Vui lòng đợi hết thời gian chờ rồi nộp lại với cùng khóa chống trùng.'
      : 'Rate limit reached (429). Please wait for the cooldown and retry safely with the same Idempotency-Key.';
  }
  if (error.category === 'provider_unavailable') {
    return locale === 'vi'
      ? 'Dịch vụ chấm điểm hiện tạm ngưng (503). Bản nháp của bạn vẫn được bảo toàn cục bộ.'
      : 'Scoring provider is temporarily unavailable (503). Your local draft remains preserved.';
  }
  return error.message;
}

export const UI_COPY = {
  vi: {
    appName: 'IELTS AI Lab',
    appScopeNote: 'Bàn học luyện Speaking & Writing song ngữ (không phải bài thi 4 kỹ năng)',
    skipToMain: 'Chuyển thẳng tới nội dung chính',
    navLabel: 'Điều hướng chính',
    openMenu: 'Mở trình đơn điều hướng',
    closeMenu: 'Đóng trình đơn',
    nav: {
      overview: 'Tổng quan & Lịch sử',
      writingTask2: 'Writing Task 2',
      writingFull: 'Writing Task 1 & 2',
      speaking: 'Speaking Part 1-3',
      mock: 'Thi thử theo kỹ năng',
      connections: 'Kết nối AI & Cài đặt',
      bank: 'Ngân hàng đề & Từ vựng',
      admin: 'Quản trị hệ thống',
    },
    controls: {
      langToggle: 'Ngôn ngữ giao diện',
      langMicrotext: 'Đổi ngôn ngữ hiển thị hướng dẫn; bài làm gốc của bạn luôn giữ nguyên văn.',
      themeLabel: 'Chế độ sáng tối',
      themeSystem: 'Theo hệ thống',
      themeLight: 'Nền sáng',
      themeDark: 'Nền tối',
      themeMicrotext: 'Áp dụng bảng 3 màu tương phản cao chuẩn WCAG AA cho cả ngày và đêm.',
    },
    apiBanner: {
      liveUnavailableTitle: 'Không kết nối được máy chủ chấm điểm (API unavailable)',
      liveUnavailableBody:
        'Ứng dụng đang ở chế độ Live thật và không tự động chuyển sang dữ liệu giả. Bản nháp trên thiết bị vẫn an toàn; hãy kiểm tra dịch vụ API hoặc thử kết nối lại.',
      fixtureActiveTitle: 'Chế độ Dev Fixture kiểm thử giao diện đang bật',
      fixtureActiveBody:
        'Kết quả trả về là dữ liệu giả lập tất định để kiểm tra hợp đồng sw-api-v1, không phải điểm giám khảo thật.',
      retryCapabilities: 'Kiểm tra lại kết nối API',
      retryCapabilitiesMicro: 'Gửi yêu cầu GET /api/v1/capabilities mà không xóa bản nháp hiện tại.',
    },
    draftStatus: {
      unsaved: 'Chưa có thay đổi lưu cục bộ',
      saved_local: 'Đã lưu trên thiết bị',
      unsynced: 'Chưa đồng bộ',
      submitted: 'Đã gửi',
    },
    writing: {
      pageTitleTask2: 'Bàn viết IELTS Writing Task 2',
      pageTitleFull: 'Bàn viết IELTS Writing (Academic & General, Task 1 & Task 2)',
      singleTaskScopeNotice:
        'Lưu ý phạm vi: Kết quả chỉ ước lượng cho riêng một bài viết đơn lẻ này, không phải điểm Writing toàn bài thi hai task và không phải điểm IELTS Overall 4 kỹ năng.',
      modeLegend: 'Chế độ luyện tập và giao thức chấm',
      modeDaily: 'Daily (Luyện hằng ngày)',
      modeAdvanced: 'Advanced (Phân tích sâu)',
      modeMock: 'Mock (Mô phỏng phòng thi, không gợi ý)',
      modeMicrotext:
        'Chế độ Mock ẩn toàn bộ gợi ý dàn ý và giữ nguyên yêu cầu model, không tự hạ cấp khi hết hạn mức.',
      promptSelectLabel: 'Chọn đề bài tổng hợp (Synthetic)',
      promptSelectMicro:
        'Mỗi đề bài lưu bản nháp tách biệt theo tài khoản đang đăng nhập và tự xóa khi đăng xuất.',
      customPromptLabel: 'Nội dung đề bài tiếng Anh (lưu nguyên văn)',
      customPromptMicro:
        'Đề bài gửi kèm bài viết để kiểm chứng mức độ bám sát yêu cầu (Task Response / Task Achievement).',
      editorLabel: 'Bài viết của bạn (Plain text, giữ nguyên xuống dòng và ký tự gốc)',
      editorMicro:
        'Tự động lưu trên thiết bị cho riêng tài khoản này. Bài viết này không dùng phút Azure Speech.',
      consentLabel: 'Tôi đồng ý gửi văn bản đề bài và bài viết này tới dịch vụ chấm điểm đã chọn để phân tích tiêu chí.',
      consentMicro:
        'Bắt buộc xác nhận trước khi gửi qua nhà cung cấp đám mây; tắt tùy chọn này sẽ giữ bài ở trạng thái bản nháp cục bộ.',
      submitBtn: 'Nộp bài viết để chấm 4 tiêu chí',
      submittingBtn: 'Đang gửi bài đúng một lần...',
      submitMicro:
        'Bài viết này không dùng phút Azure Speech. Nếu mạng chập chờn hoặc gặp mã 429, bấm nộp lại sẽ dùng cùng khóa chống trùng (Idempotency-Key).',
      clearDraftBtn: 'Xóa bản nháp của đề này',
      clearDraftMicro: 'Chỉ xóa bản nháp của đề hiện tại trên thiết bị này.',
      wordCountLabel: 'Số từ hiện tại',
      timerLabel: 'Thời gian làm bài',
      pauseTimerBtn: 'Tạm dừng đồng hồ',
      resumeTimerBtn: 'Tiếp tục đồng hồ',
      timerMicro: 'Bộ đếm neo theo mốc thời gian thực, không bị đặt lại khi giao diện cập nhật.',
    },
    job: {
      heading: 'Trạng thái xử lý bài chấm (Job Tracker)',
      queued: 'Đang xếp hàng chờ xử lý (queued)',
      processing: 'Đang phân tích tiêu chí và kiểm chứng trích dẫn (processing)',
      succeeded: 'Đã hoàn tất kết quả chấm (succeeded)',
      deferred: 'Tạm hoãn xử lý (deferred): Hệ thống đã dừng tự động hỏi lặp',
      failed: 'Xử lý thất bại (failed)',
      cancelled: 'Đã hủy yêu cầu (cancelled)',
      manualPollBtn: 'Kiểm tra trạng thái ngay',
      manualRetryDeferredBtn: 'Thử chạy lại job tạm hoãn',
      jobMicro:
        'Khi job ở trạng thái deferred, ứng dụng dừng tự động tải lại để bảo vệ hạn mức; bạn chủ động bấm thử lại khi sẵn sàng.',
    },
    result: {
      heading: 'Phiếu nhận xét 4 tiêu chí & Kiểm chứng nguyên văn',
      submissionHeading: 'Bài làm gốc của bạn (chạm trích dẫn để đối chiếu đoạn gốc)',
      overallLabel: 'Ước lượng phạm vi riêng bài đơn lẻ này',
      overallNullBadge: 'Chưa gán điểm tổng hợp (null, khác 0)',
      overallNullExplanation:
        'Giá trị null nghĩa là hệ thống chủ động để trống ước lượng tổng hợp (ví dụ đang chờ người chấm kiểm tra hoặc thiếu tiêu chí âm thanh), hoàn toàn khác với điểm 0 và tuyệt đối không phải điểm IELTS Overall 4 kỹ năng.',
      overallNumericExplanation:
        'Con số này chỉ phản ánh riêng một bài nộp đơn lẻ hiện tại theo giao thức bên dưới (trong đề thi Writing thật, Task 2 có trọng số gấp đôi Task 1), không đại diện cho điểm IELTS Overall 4 kỹ năng hay chứng chỉ chính thức.',
      qualityLabel: 'Mức độ tin cậy kết quả',
      qualityExplanations: {
        provisional:
          'Ước lượng sơ bộ dùng cho ôn tập nội bộ (provisional); chưa đối chiếu với tập bài mẫu hiệu chuẩn nhiều giám khảo.',
        incomplete:
          'Thiếu dữ liệu đầu vào bắt buộc (ví dụ thiếu âm thanh Azure Speech cho Phát âm hoặc thiếu ảnh biểu đồ rõ nét cho Task 1).',
        needs_human_review:
          'Cần người hướng dẫn kiểm tra lại thủ công trước khi rút ra kết luận học tập.',
        calibrated:
          'Đã đối chiếu theo giao thức hiệu chuẩn nội bộ trong phạm vi bài đơn lẻ (không thay thế kỳ thi IELTS chính thức).',
      },
      criterionWithheldNote:
        'Tiêu chí này chủ động để trống (null, khác 0) và không gắn trích dẫn vì thiếu dữ liệu âm thanh hoặc đang chờ người chấm kiểm tra.',
      nextStepsHeading: 'Bước ôn tập tiếp theo',
      practiceAgainBtn: 'Luyện lại hoặc viết bản sửa trên bàn học',
      practiceAgainMicro:
        'Quay lại vùng soạn thảo hoặc thu âm để cải thiện bài làm theo nhận xét phía trên.',
      openBankBtn: 'Lưu cụm từ vào Sổ từ vựng & chọn đề tiếp theo',
      openBankMicro:
        'Mở Ngân hàng đề & Sổ từ vựng cục bộ để ghi lại cấu trúc hữu ích hoặc đổi chủ đề luyện tập.',
      versionsLabel: 'Phiên bản Rubric / Giao thức / Model / Hiệu chuẩn',
      limitationsHeading: 'Giới hạn áp dụng bắt buộc lưu ý',
      evidenceSelectBtn: 'Đối chiếu đoạn trích trong bài gốc',
      evidenceSelectMicro:
        'Tô sáng bằng nút văn bản an toàn theo vị trí Unicode code point gốc; từ chối tô sáng nếu trích dẫn không khớp.',
      clearHighlightBtn: 'Bỏ chọn đoạn tô sáng',
      clearHighlightMicro: 'Hiển thị lại toàn bộ bài làm ở trạng thái đọc bình thường.',
      evidenceMismatchAlertTitle: 'Phát hiện lỗi trích dẫn không khớp bài gốc',
      evidenceMismatchAlertBody:
        'Hệ thống đã chặn việc tô sáng nhầm câu vì đoạn trích trả về không khớp chính xác vị trí ký tự Unicode trên bài nộp của bạn. Bạn có thể bấm Báo nhận xét sai ở tiêu chí này với phân loại lỗi quan sát được (observable_error).',
      reportWrongBtn: 'Báo nhận xét sai',
      reportWrongMicro:
        'Phản hồi của bạn không tự thay đổi kết quả hiện tại; mã biên nhận chỉ hiển thị khi máy chủ xác nhận lưu thành công.',
    },
    dispute: {
      dialogTitle: 'Báo nhận xét hoặc trích dẫn chưa chính xác',
      referenceKindLegend: 'Căn cứ báo lỗi của bạn',
      kindObservable: 'Lỗi kiểm chứng được trên bài (trích dẫn không tồn tại, lệch câu, sai quy tắc)',
      kindHumanSame: 'Có điểm chấm của giáo viên / giám khảo trên chính bài nộp này',
      kindSelfReport: 'Tự khai kết quả thi trước đây (tín hiệu tham khảo chưa xác minh)',
      kindMicrotext:
        'Tự khai band cũ được ghi nhận là phản hồi chưa xác minh (unverified_dispute) và không bao giờ dùng để ép tăng điểm bài này.',
      reasonLabel: 'Tóm tắt ngắn lý do báo lỗi',
      reasonMicro: 'Ví dụ: Trích dẫn không khớp nguyên văn hoặc thiếu ý đoạn hai.',
      reportedBandLabel: 'Mức band đối chiếu (tùy chọn, từ 1.0 đến 9.0)',
      reportedBandMicro: 'Chỉ dùng để ghi log điều tra sai lệch, không sửa điểm hiển thị.',
      descriptionLabel: 'Mô tả chi tiết điểm chưa hợp lý',
      descriptionMicro: 'Nêu rõ câu văn hoặc tiêu chí cần đội ngũ kiểm tra lại.',
      submitBtn: 'Gửi biên nhận báo lỗi',
      cancelBtn: 'Đóng hộp thoại',
      submitMicro:
        'Phản hồi của bạn không tự thay đổi kết quả. Chỉ hiện mã biên nhận khi API phản hồi mã 201.',
      receiptConfirmedPrefix: 'Đã ghi nhận báo lỗi. Mã biên nhận từ máy chủ:',
      blockedCapabilityMsg:
        'Chức năng tiếp nhận khiếu nại (disputes.intake) hiện chưa sẵn sàng trên máy chủ nên chưa thể gửi báo cáo.',
    },
  },
  en: {
    appName: 'IELTS AI Lab',
    appScopeNote: 'Bilingual Speaking & Writing study desk (never a 4-skill IELTS exam service)',
    skipToMain: 'Skip to main content',
    navLabel: 'Primary',
    openMenu: 'Open navigation menu',
    closeMenu: 'Close menu',
    nav: {
      overview: 'Overview & History',
      writingTask2: 'Writing Task 2',
      writingFull: 'Writing Task 1 & 2',
      speaking: 'Speaking Parts 1-3',
      mock: 'Skill Mock Check',
      connections: 'AI Connections & Settings',
      bank: 'Question Bank & Vocabulary',
      admin: 'Admin Console',
    },
    controls: {
      langToggle: 'Interface language',
      langMicrotext: 'Switches UI guidance language while keeping your English submission text untouched.',
      themeLabel: 'Color scheme',
      themeSystem: 'System default',
      themeLight: 'Light paper',
      themeDark: 'Dark slate',
      themeMicrotext: 'Applies the 3-token WCAG AA high-contrast palette across light and dark views.',
    },
    apiBanner: {
      liveUnavailableTitle: 'Scoring backend is unreachable (API unavailable)',
      liveUnavailableBody:
        'Live API mode is active and never silently falls back to fake scores. Your local draft stays safe on this device until the API is online.',
      fixtureActiveTitle: 'Dev Fixture verification mode is active',
      fixtureActiveBody:
        'Responses come from the deterministic sw-api-v1 test fixture, not a live IELTS examiner.',
      retryCapabilities: 'Retry API connection check',
      retryCapabilitiesMicro: 'Calls GET /api/v1/capabilities without discarding your local draft.',
    },
    draftStatus: {
      unsaved: 'No local changes saved yet',
      saved_local: 'Saved on this device (đã lưu trên thiết bị)',
      unsynced: 'Pending sync (chưa đồng bộ)',
      submitted: 'Submitted (đã gửi)',
    },
    writing: {
      pageTitleTask2: 'IELTS Writing Task 2 Study Desk',
      pageTitleFull: 'IELTS Writing Study Desk (Academic & General, Task 1 & Task 2)',
      singleTaskScopeNotice:
        'Scope notice: Results estimate only this single submitted task, never a full two-task IELTS Writing band and never a 4-skill IELTS Overall score.',
      modeLegend: 'Practice mode and scoring protocol',
      modeDaily: 'Daily (Guided practice)',
      modeAdvanced: 'Advanced (Detailed rubric critique)',
      modeMock: 'Mock (Exam conditions, zero hints)',
      modeMicrotext:
        'Mock mode hides all structural hints and preserves strict protocol rules without silent model downgrades.',
      promptSelectLabel: 'Select synthetic practice prompt',
      promptSelectMicro:
        'Drafts are strictly isolated per signed-in user and prompt, and wiped automatically upon sign-out.',
      customPromptLabel: 'English task prompt (stored verbatim)',
      customPromptMicro:
        'Submitted alongside your response to verify Task Response or Task Achievement.',
      editorLabel: 'Your essay response (plain text, exact line breaks preserved)',
      editorMicro:
        'Autosaved locally for the active account only. This writing submission uses zero Azure Speech minutes.',
      consentLabel: 'I consent to sending this prompt and essay text to the selected scoring provider for rubric evaluation.',
      consentMicro:
        'Required before external provider submission; unchecking keeps your essay local only.',
      submitBtn: 'Submit essay for 4-criterion critique',
      submittingBtn: 'Submitting once safely...',
      submitMicro:
        'This writing submission uses zero Azure Speech minutes. Retries after network drops or HTTP 429 reuse the exact same Idempotency-Key.',
      clearDraftBtn: 'Clear draft for this prompt',
      clearDraftMicro: 'Removes only the current prompt draft for your account on this device.',
      wordCountLabel: 'Word count',
      timerLabel: 'Elapsed study time',
      pauseTimerBtn: 'Pause timer',
      resumeTimerBtn: 'Resume timer',
      timerMicro: 'Anchored to elapsed timestamps so UI re-renders never reset your clock.',
    },
    job: {
      heading: 'Assessment Job Status Tracker',
      queued: 'Queued for rubric worker (queued)',
      processing: 'Evaluating criteria and verifying quotes (processing)',
      succeeded: 'Assessment ready (succeeded)',
      deferred: 'Deferred (deferred): automatic polling has stopped',
      failed: 'Job failed (failed)',
      cancelled: 'Job cancelled (cancelled)',
      manualPollBtn: 'Refresh job status now',
      manualRetryDeferredBtn: 'Deliberately retry deferred job',
      jobMicro:
        'Deferred jobs stop auto-polling immediately to protect quota; click retry deliberately when ready.',
    },
    result: {
      heading: '4-Criterion Critique Sheet & Verbatim Quote Verification',
      submissionHeading: 'Your Verbatim Submission (select a quote to locate exact clause)',
      overallLabel: 'Single-task scoped estimate',
      overallNullBadge: 'Withheld / Not estimated (null, distinct from 0)',
      overallNullExplanation:
        'A null value means the overall estimate is intentionally withheld (for example pending human review or missing acoustic audio), which is strictly distinct from Band 0 and never represents a 4-skill IELTS Overall score.',
      overallNumericExplanation:
        'This figure reflects only this single task submission under the listed protocol (in a full Writing exam, Task 2 carries twice the weight of Task 1) and never represents a 4-skill IELTS Overall score or official certificate.',
      qualityLabel: 'Assessment quality status',
      qualityExplanations: {
        provisional:
          'Provisional practice estimate for study guidance; not yet anchored against a human-scored calibration cohort.',
        incomplete:
          'Incomplete evaluation due to missing required input (such as verified acoustic audio for Pronunciation or a legible Task 1 chart).',
        needs_human_review:
          'Flagged for human tutor review before drawing study conclusions.',
        calibrated:
          'Aligned to an internal single-task calibration protocol (still distinct from an official 4-skill IELTS certificate).',
      },
      criterionWithheldNote:
        'This criterion is intentionally withheld (null, distinct from Band 0) with zero evidence spans because required audio or human review is absent.',
      nextStepsHeading: 'Next study step',
      practiceAgainBtn: 'Revise or practice again on desk',
      practiceAgainMicro:
        'Returns focus to the practice desk so you can apply the criterion feedback above.',
      openBankBtn: 'Save collocations & pick next prompt in Question Bank',
      openBankMicro:
        'Opens the local Vocabulary Notebook and Synthetic Question Bank to record lexical notes or select a new topic.',
      versionsLabel: 'Rubric / Protocol / Model / Calibration versions',
      limitationsHeading: 'Mandatory scope limitations',
      evidenceSelectBtn: 'Highlight verbatim quote in submission',
      evidenceSelectMicro:
        'Highlights safe React text nodes via 0-based Unicode code points; blocks wrong highlights on mismatch.',
      clearHighlightBtn: 'Clear active highlight',
      clearHighlightMicro: 'Restores plain reading view across your submission.',
      evidenceMismatchAlertTitle: 'Unverified quote mismatch blocked',
      evidenceMismatchAlertBody:
        'Highlighting was refused because the returned quote did not match the exact Unicode code-point span in your raw submission. You can report this criterion using observable_error.',
      reportWrongBtn: 'Report inaccurate feedback',
      reportWrongMicro:
        'Your report does not automatically change the score; a receipt ID appears only after HTTP 201 confirmation.',
    },
    dispute: {
      dialogTitle: 'Report Inaccurate Criterion Feedback or Quote',
      referenceKindLegend: 'Basis for your report',
      kindObservable: 'Observable defect (fabricated quote, offset mismatch, rule error)',
      kindHumanSame: 'Human tutor/examiner score on this exact submission',
      kindSelfReport: 'Self-reported prior test band (unverified learner signal)',
      kindMicrotext:
        'Self-reported prior bands are logged as unverified_dispute and never force or inflate the displayed band.',
      reasonLabel: 'Short reason code or summary',
      reasonMicro: 'Example: Quote mismatch on paragraph two or overlooked counter-argument.',
      reportedBandLabel: 'Reference band if applicable (optional, 1.0 to 9.0)',
      reportedBandMicro: 'Logged for calibration review only; never overwrites model output.',
      descriptionLabel: 'Detailed explanation',
      descriptionMicro: 'Describe the specific sentence or rubric descriptor issue for review.',
      submitBtn: 'Submit dispute report',
      cancelBtn: 'Close dialog',
      submitMicro:
        'Your report does not automatically change the score. Receipt ID is shown only upon confirmed HTTP 201.',
      receiptConfirmedPrefix: 'Dispute recorded. Confirmed server receipt ID:',
      blockedCapabilityMsg:
        'Dispute intake (disputes.intake) is currently unavailable on the backend, so this report could not be sent.',
    },
  },
} as const;
