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
      'Gợi ý cấu trúc (chỉ hiện ở chế độ Luyện tập): Nêu rõ quan điểm xuyên suốt, phân tích mặt lợi và giới hạn của cả hai hướng phân bổ ngân sách và đưa ví dụ cụ thể.',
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
  {
    id: 'wrt-t1-acad-bar',
    skill: 'writing',
    task: 'task1',
    module: 'academic',
    topicTag: 'Higher Education & Study Habits',
    titleVi: 'Biểu đồ cột số giờ tự học trung bình của sinh viên 4 khoa (Academic Task 1)',
    titleEn: 'Weekly Independent Study Hours Across Four University Faculties (Academic Task 1)',
    promptEn:
      'The bar chart compares the average number of hours per week spent on independent study by undergraduates across four faculties (Engineering, Humanities, Business, and Medicine) in 2015 and 2025. Summarise the information by selecting and reporting the main features, and make comparisons where relevant.',
    guidanceVi:
      'Gợi ý cấu trúc: Viết đoạn Overview nêu xu hướng tăng ở cả 4 khoa và bước vượt lên của ngành Kỹ thuật.',
    guidanceEn:
      'Practice tip: Write a clear Overview noting upward trends across all four faculties and Engineering overtaking Humanities.',
    sourceLabel: 'LumiBand Original Synthetic Item',
    licenseLabel: 'Internal Synthetic (CC0 / Safe for Cloud & Local Verification)',
  },
  {
    id: 'wrt-t2-public-health',
    skill: 'writing',
    task: 'task2',
    module: 'academic',
    topicTag: 'Public Health & Policy',
    titleVi: 'Chính sách y tế công cộng so với trách nhiệm lối sống cá nhân',
    titleEn: 'Government Policy vs Individual Responsibility for Public Health',
    promptEn:
      'Some people believe that governments should take primary responsibility for improving public health through regulations and public facilities, while others think individuals must manage their own diet and lifestyle. Discuss both views and give your own opinion.',
    guidanceVi:
      'Gợi ý cấu trúc: Phân tích vai trò hạ tầng và quy định nhà nước song song với thói quen sinh hoạt hằng ngày của cá nhân.',
    guidanceEn:
      'Practice tip: Balance structural state regulation and public facilities with daily individual lifestyle habits.',
    sourceLabel: 'LumiBand Original Synthetic Item',
    licenseLabel: 'Internal Synthetic (CC0 / Safe for Cloud & Local Verification)',
  },
] as const;

export function localizeApiErrorMessage(
  error: { category: string; code: string; message: string },
  locale: UiLocale,
): string {
  if (error.code === 'payload_too_large') {
    return locale === 'vi'
      ? 'Bài nộp vượt quá giới hạn 64 KiB (65.536 byte) của máy chủ (payload_too_large). Bạn hãy rút gọn bớt nội dung rồi gửi lại nhé; bản nháp hiện tại vẫn được lưu an toàn trên thiết bị.'
      : 'Your submission exceeds the 64 KiB (65,536 bytes) server limit (payload_too_large). Please shorten the text and try again; your local draft remains safely saved on this device.';
  }
  if (error.category === 'network_unreachable') {
    return locale === 'vi'
      ? 'Không thể kết nối tới máy chủ chấm điểm. Bản nháp của bạn vẫn được lưu an toàn trên thiết bị.'
      : 'Unable to reach the scoring server. Your local draft remains safely stored on this device.';
  }
  if (error.category === 'invalid_json') {
    return locale === 'vi'
      ? 'Máy chủ phản hồi dữ liệu chưa đúng định dạng (invalid JSON). Bản nháp của bạn vẫn được lưu an toàn trên thiết bị.'
      : 'The server returned an unreadable response (invalid JSON). Your local draft remains safe on this device.';
  }
  if (error.category === 'unauthorized') {
    return locale === 'vi'
      ? 'Phiên đăng nhập chưa xác thực hoặc đã hết hạn (401). Bản nháp của bạn vẫn được giữ an toàn trên thiết bị.'
      : 'Your session has expired or is not signed in (401). Your local draft remains safely saved on this device.';
  }
  if (error.category === 'rate_limited') {
    return locale === 'vi'
      ? 'Hệ thống đang nhận nhiều yêu cầu chấm cùng lúc (429). Bạn vui lòng đợi ít giây rồi bấm nộp lại; ứng dụng sẽ tự chống gửi trùng bài.'
      : 'Too many requests right now (429). Please wait for the short cooldown and submit again safely without creating duplicates.';
  }
  if (error.category === 'provider_unavailable') {
    return locale === 'vi'
      ? 'Dịch vụ chấm điểm hiện tạm bận (503). Bản nháp của bạn vẫn được lưu an toàn trên thiết bị.'
      : 'The scoring service is temporarily unavailable (503). Your local draft remains safely saved on this device.';
  }
  return error.message;
}

export function localizeCapabilityReason(
  reason: string | null | undefined,
  locale: UiLocale,
): string {
  if (!reason) return '';
  if (locale !== 'vi') return reason;
  const trimmed = reason.trim();
  const normalized = trimmed.toLowerCase();
  if (
    normalized.includes('rubric calibration in progress') &&
    normalized.includes('mock blocked')
  ) {
    return 'Đang hiệu chuẩn bộ tiêu chí chấm; chế độ Luyện hằng ngày và Phân tích sâu hoạt động bình thường, chế độ Thi thử tạm khóa.';
  }
  if (
    normalized.includes('mock closed until verified calibration artifact')
  ) {
    return 'Chế độ Thi thử tạm đóng cho tới khi hoàn tất bộ chuẩn hiệu chuẩn đã xác minh.';
  }
  if (
    normalized.includes('writing task 1 live scoring is feature-gated') ||
    normalized.includes('task 1 live scoring gated')
  ) {
    return 'Chấm trực tiếp Writing Task 1 đang tạm khóa ở phiên bản v1; bạn vẫn có thể luyện viết và lưu nháp cục bộ.';
  }
  if (
    normalized.includes('connect personal azure speech') ||
    normalized.includes('pronunciation remains unscored') ||
    normalized.includes('without azure speech')
  ) {
    return 'Chưa kết nối khóa Azure Speech cá nhân nên tiêu chí Phát âm tạm để trống và Thi thử Speaking tạm khóa.';
  }
  return trimmed;
}

export const UI_COPY = {
  vi: {
    appName: 'IELTS AI Lab',
    appScopeNote: 'Không gian luyện IELTS Speaking & Writing cá nhân',
    skipToMain: 'Chuyển thẳng tới nội dung chính',
    navLabel: 'Điều hướng chính',
    openMenu: 'Mở trình đơn điều hướng',
    closeMenu: 'Đóng trình đơn',
    navGroups: {
      study: 'Không gian luyện tập',
      system: 'Cấu hình & Hệ thống',
    },
    rail: {
      collapse: 'Thu gọn thanh điều hướng',
      expand: 'Mở rộng thanh điều hướng',
    },
    nav: {
      overview: 'Tổng quan & Lịch sử',
      writingTask2: 'Writing Task 2',
      writingFull: 'Writing Task 1 & 2',
      speaking: 'Phòng luyện Speaking',
      mock: 'Thi thử theo kỹ năng',
      connections: 'Kết nối & Quyền riêng tư',
      bank: 'Ngân hàng đề & Từ vựng',
      admin: 'Quản trị hệ thống',
    },
    controls: {
      langToggle: 'Ngôn ngữ giao diện',
      langMicrotext:
        'Đổi ngôn ngữ hiển thị hướng dẫn; bài làm tiếng Anh của bạn luôn giữ nguyên văn.',
      themeLabel: 'Giao diện sáng tối',
      themeSystem: 'Hệ thống',
      themeLight: 'Sáng',
      themeDark: 'Tối',
      themeMicrotext:
        'Chọn giao diện sáng hoặc tối dịu mắt cho phiên học dài.',
    },
    apiBanner: {
      liveUnavailableTitle: 'Chưa kết nối được máy chủ chấm điểm (API unavailable)',
      liveUnavailableBody:
        'Ứng dụng đang chạy chế độ kết nối trực tiếp và không tự chuyển sang điểm mẫu. Bản nháp trên thiết bị vẫn an toàn; bạn hãy kiểm tra dịch vụ API rồi thử lại.',
      fixtureActiveTitle: 'Chế độ mô phỏng giao diện (Dev Fixture)',
      fixtureActiveBody:
        'Đang dùng dữ liệu mẫu nội bộ để xem trước trải nghiệm sw-api-v1, không phải điểm chấm từ giám khảo thật.',
      retryCapabilities: 'Thử kết nối lại',
      retryCapabilitiesMicro:
        'Kiểm tra lại trạng thái máy chủ mà không làm mất bản nháp hiện tại.',
    },
    draftStatus: {
      unsaved: 'Chưa có thay đổi mới',
      saved_local: 'Đã lưu trên thiết bị',
      unsynced: 'Chưa đồng bộ',
      submitted: 'Đã gửi',
    },
    writing: {
      pageTitleTask2: 'Bàn viết IELTS Writing Task 2',
      pageTitleFull: 'Bàn viết IELTS Writing Task 1 & Task 2',
      singleTaskScopeNotice:
        'Kết quả chỉ ước lượng riêng bài viết đơn lẻ này, không phải điểm Writing gộp 2 task hay IELTS Overall 4 kỹ năng.',
      modeLegend: 'Chế độ luyện tập',
      modeDaily: 'Luyện hằng ngày',
      modeAdvanced: 'Phân tích sâu',
      modeMock: 'Thi thử',
      modeMicrotext:
        'Chế độ Thi thử ẩn toàn bộ gợi ý cấu trúc và giữ nguyên tiêu chuẩn chấm, không tự hạ cấp model khi hết hạn mức.',
      promptSelectLabel: 'Chọn đề luyện tập (Biên soạn độc lập)',
      promptSelectMicro:
        'Mỗi đề bài lưu bản nháp riêng cho tài khoản của bạn trên thiết bị này và tự xóa khi đăng xuất.',
      customPromptLabel: 'Nội dung đề bài tiếng Anh',
      customPromptMicro:
        'Đề bài gửi kèm bài viết để đối chiếu mức độ đáp ứng yêu cầu đề (Task Response / Task Achievement).',
      editorLabel: 'Bài viết của bạn',
      editorMicro:
        'Tự động lưu trên thiết bị khi bạn gõ và giữ nguyên cách chia đoạn gốc.',
      consentLabel:
        'Tôi đồng ý gửi đề bài và bài viết này tới dịch vụ chấm điểm để phân tích 4 tiêu chí.',
      consentMicro:
        'Cần xác nhận trước khi gửi chấm; bỏ chọn sẽ giữ bài viết chỉ lưu cục bộ trên thiết bị.',
      submitBtn: 'Nhận đánh giá 4 tiêu chí',
      submittingBtn: 'Đang gửi bài viết...',
      submitMicro:
        'Nếu mạng chập chờn hoặc tạm quá tải, bạn có thể bấm gửi lại an toàn mà không lo trùng bài.',
      clearDraftBtn: 'Xóa bản nháp đề này',
      clearDraftMicro: 'Chỉ xóa bản nháp của đề đang chọn trên thiết bị này.',
      wordCountLabel: 'Số từ',
      timerLabel: 'Thời gian',
      pauseTimerBtn: 'Tạm dừng',
      resumeTimerBtn: 'Tiếp tục',
      timerMicro:
        'Đồng hồ ghi nhận thời gian luyện tập thực tế để bạn tự căn nhịp làm bài.',
    },
    job: {
      heading: 'Tiến trình chấm bài',
      queued: 'Đang chờ tới lượt chấm (queued)...',
      processing: 'Đang phân tích 4 tiêu chí và đối chiếu trích dẫn (processing)...',
      succeeded: 'Đã hoàn tất nhận xét (succeeded)',
      deferred:
        'Tạm chờ hạn mức chấm (deferred): Bài làm đã lưu an toàn, bạn có thể bấm chấm lại khi sẵn sàng.',
      failed: 'Chưa hoàn tất lượt chấm (failed)',
      cancelled: 'Đã hủy lượt chấm (cancelled)',
      manualPollBtn: 'Kiểm tra lại trạng thái',
      manualRetryDeferredBtn: 'Chấm lại bài đã lưu',
      jobMicro:
        'Khi tạm chờ hạn mức, ứng dụng không tự tải lại liên tục để bảo vệ lượt chấm của bạn.',
    },
    result: {
      heading: 'Nhận xét chi tiết theo 4 tiêu chí IELTS',
      submissionHeading: 'Bài làm gốc của bạn',
      overallLabel: 'Ước lượng cho riêng bài này',
      overallNullBadge: 'Chưa gán điểm tổng hợp',
      overallNullExplanation:
        'Hệ thống chủ động để trống điểm tổng hợp khi chờ giáo viên xem lại hoặc chưa có dữ liệu âm thanh (hoàn toàn khác với mức 0 và không phải điểm IELTS Overall 4 kỹ năng).',
      overallNumericExplanation:
        'Mức điểm này chỉ ước lượng cho riêng bài đơn lẻ hiện tại (trong bài thi Writing thật, Task 2 có trọng số gấp đôi Task 1), không phải điểm IELTS Overall 4 kỹ năng.',
      qualityLabel: 'Trạng thái đánh giá',
      qualityExplanations: {
        provisional:
          'Ước lượng sơ bộ phục vụ tự luyện tập; chưa đối chiếu với hội đồng chấm mẫu nhiều giám khảo.',
        incomplete:
          'Chưa đủ dữ liệu đầu vào cho toàn bộ tiêu chí (ví dụ chưa bật âm thanh Azure Speech cho Phát âm hoặc thiếu ảnh biểu đồ rõ nét cho Task 1).',
        needs_human_review:
          'Cần giáo viên hoặc người hướng dẫn xem lại trước khi chốt kết luận ôn tập.',
        calibrated:
          'Đã đối chiếu theo bộ tiêu chuẩn hiệu chuẩn nội bộ cho bài đơn lẻ (không thay thế chứng chỉ IELTS chính thức).',
      },
      criterionWithheldNote:
        'Bạn có thể kết nối khóa Azure Speech cá nhân trong Cài đặt khi muốn chấm thêm Phát âm từ tệp ghi âm thật; mức để trống hoàn toàn khác với điểm 0.',
      nextStepsHeading: 'Bước luyện tập tiếp theo',
      practiceAgainBtn: 'Viết bản sửa trên bàn học',
      practiceAgainSpeakingBtn: 'Luyện nói lại trên bàn học',
      practiceAgainMicro:
        'Quay lại bàn luyện tập để cải thiện bài làm dựa trên gợi ý của từng tiêu chí.',
      openBankBtn: 'Lưu cụm từ vào Sổ từ vựng & chọn đề mới',
      openBankMicro:
        'Mở Ngân hàng đề & Sổ từ vựng cá nhân để ghi chú collocation hữu ích.',
      versionsLabel: 'Chi tiết phiên bản chấm',
      limitationsHeading: 'Lưu ý phạm vi đánh giá',
      evidenceSelectBtn: 'Xem câu này trong bài viết',
      evidenceSelectMicro:
        'Cuộn tới và tô sáng đúng câu trích dẫn trong bài gốc của bạn.',
      clearHighlightBtn: 'Bỏ tô sáng',
      clearHighlightMicro: 'Trở về chế độ đọc toàn bài bình thường.',
      evidenceMismatchAlertTitle: 'Đã chặn trích dẫn chưa khớp nguyên văn',
      evidenceMismatchAlertBody:
        'Một đoạn trích trả về không khớp chính xác với câu chữ trong bài nộp gốc nên hệ thống không tô sáng nhầm vị trí. Bạn có thể gửi phản hồi ở tiêu chí này (observable_error).',
      reportWrongBtn: 'Phản hồi nhận xét chưa chuẩn',
      reportWrongMicro:
        'Phản hồi giúp cải thiện chất lượng chấm và không tự động thay đổi điểm số hiện tại.',
    },
    dispute: {
      dialogTitle: 'Phản hồi nhận xét hoặc trích dẫn chưa chuẩn',
      referenceKindLegend: 'Cơ sở phản hồi của bạn',
      kindObservable:
        'Lỗi quan sát được trên bài (trích dẫn lệch câu, thiếu ý đã viết, sai quy tắc đề)',
      kindHumanSame: 'Có điểm chấm của giáo viên trên chính bài làm này',
      kindSelfReport: 'Dựa trên điểm thi hoặc kết quả tự luyện trước đây',
      kindMicrotext:
        'Điểm tự khai trước đây được ghi nhận là tín hiệu tham khảo (unverified_dispute) và không dùng để tự động nâng điểm bài này.',
      reasonLabel: 'Tóm tắt điểm cần xem lại',
      reasonMicro: 'Ví dụ: Trích dẫn đoạn 2 chưa khớp hoặc nhận xét bỏ sót luận điểm.',
      reportedBandLabel: 'Mức band tham chiếu (tùy chọn, 1.0 đến 9.0)',
      reportedBandMicro:
        'Dùng cho việc đối chiếu chất lượng chấm, không tự động sửa điểm hiển thị.',
      descriptionLabel: 'Mô tả cụ thể',
      descriptionMicro:
        'Ghi rõ câu văn hoặc tiêu chí bạn muốn đội ngũ chuyên môn kiểm tra lại.',
      submitBtn: 'Gửi phản hồi',
      cancelBtn: 'Đóng',
      submitMicro:
        'Mã biên nhận chỉ hiển thị sau khi máy chủ xác nhận đã lưu phản hồi (HTTP 201).',
      receiptConfirmedPrefix: 'Đã ghi nhận phản hồi. Mã biên nhận:',
      blockedCapabilityMsg:
        'Cổng tiếp nhận phản hồi (disputes.intake) hiện tạm ngưng trên máy chủ nên chưa thể gửi lúc này.',
    },
  },
  en: {
    appName: 'IELTS AI Lab',
    appScopeNote: 'Personal IELTS Speaking & Writing Studio',
    skipToMain: 'Skip to main content',
    navLabel: 'Primary navigation',
    openMenu: 'Open navigation menu',
    closeMenu: 'Close menu',
    navGroups: {
      study: 'Practice Studio',
      system: 'Configuration & System',
    },
    rail: {
      collapse: 'Collapse navigation rail',
      expand: 'Expand navigation rail',
    },
    nav: {
      overview: 'Overview & History',
      writingTask2: 'Writing Task 2',
      writingFull: 'Writing Task 1 & 2',
      speaking: 'Speaking Studio',
      mock: 'Skill Mock',
      connections: 'Connections & Privacy',
      bank: 'Prompts & Vocabulary',
      admin: 'System Admin',
    },
    controls: {
      langToggle: 'Display language',
      langMicrotext:
        'Changes guidance language while keeping your English submission text untouched.',
      themeLabel: 'Appearance',
      themeSystem: 'System',
      themeLight: 'Light',
      themeDark: 'Dark',
      themeMicrotext:
        'Choose a comfortable light or dark appearance for long study sessions.',
    },
    apiBanner: {
      liveUnavailableTitle: 'Scoring server unreachable (API unavailable)',
      liveUnavailableBody:
        'Live API mode is active and never falls back to sample scores. Your local draft remains safe on this device while you reconnect.',
      fixtureActiveTitle: 'Preview Fixture Mode Active',
      fixtureActiveBody:
        'Showing sample sw-api-v1 responses for studio preview, not a live examiner score.',
      retryCapabilities: 'Retry connection',
      retryCapabilitiesMicro:
        'Checks server availability without affecting your local draft.',
    },
    draftStatus: {
      unsaved: 'No recent edits',
      saved_local: 'Saved on this device',
      unsynced: 'Saved locally (retry ready)',
      submitted: 'Submitted',
    },
    writing: {
      pageTitleTask2: 'IELTS Writing Task 2 Studio',
      pageTitleFull: 'IELTS Writing Task 1 & Task 2 Studio',
      singleTaskScopeNotice:
        'Results estimate only this single submitted task, never a combined two-task Writing band or a 4-skill IELTS Overall score.',
      modeLegend: 'Practice mode',
      modeDaily: 'Daily',
      modeAdvanced: 'In-depth',
      modeMock: 'Exam Mock',
      modeMicrotext:
        'Exam Mock hides structural tips and preserves strict scoring standards without silent model downgrades.',
      promptSelectLabel: 'Choose a practice prompt',
      promptSelectMicro:
        'Drafts are saved privately per account and prompt on this device, and cleared on sign-out.',
      customPromptLabel: 'English task prompt',
      customPromptMicro:
        'Sent alongside your essay to evaluate Task Response or Task Achievement.',
      editorLabel: 'Your essay',
      editorMicro:
        'Autosaved locally as you type with your exact paragraph breaks preserved.',
      consentLabel:
        'I agree to send this prompt and essay to the scoring service for 4-criterion feedback.',
      consentMicro:
        'Required before cloud scoring; unchecking keeps your draft saved locally only.',
      submitBtn: 'Get 4-criterion feedback',
      submittingBtn: 'Submitting your essay...',
      submitMicro:
        'If your connection drops or hits a short cooldown, retrying submits safely without creating duplicates.',
      clearDraftBtn: 'Clear draft for this prompt',
      clearDraftMicro:
        'Removes only the current prompt draft for your account on this device.',
      wordCountLabel: 'Words',
      timerLabel: 'Elapsed time',
      pauseTimerBtn: 'Pause',
      resumeTimerBtn: 'Resume',
      timerMicro:
        'Tracks your active writing time calmly without resetting on screen updates.',
    },
    job: {
      heading: 'Feedback Progress',
      queued: 'In queue for rubric review (queued)...',
      processing: 'Reviewing 4 criteria and verifying quotes (processing)...',
      succeeded: 'Feedback ready (succeeded)',
      deferred:
        'Paused to protect quota (deferred): Your submission is saved safely so you can retry whenever ready.',
      failed: 'Review could not complete (failed)',
      cancelled: 'Review cancelled (cancelled)',
      manualPollBtn: 'Check status now',
      manualRetryDeferredBtn: 'Retry saved submission',
      jobMicro:
        'Paused submissions wait calmly for your manual retry to protect your quota.',
    },
    result: {
      heading: '4-Criterion IELTS Feedback',
      submissionHeading: 'Your Original Submission',
      overallLabel: 'Estimate for this single task',
      overallNullBadge: 'Overall band not assigned',
      overallNullExplanation:
        'The overall estimate is intentionally left blank pending tutor review or acoustic audio (distinct from Band 0 and never a 4-skill IELTS Overall score).',
      overallNumericExplanation:
        'This estimate reflects only this single task submission (in a full Writing test, Task 2 carries twice the weight of Task 1) and never represents a 4-skill IELTS Overall score.',
      qualityLabel: 'Evaluation status',
      qualityExplanations: {
        provisional:
          'Provisional study estimate for personal practice; not yet anchored to a multi-examiner calibration panel.',
        incomplete:
          'Some required inputs were absent (such as verified Azure Speech audio for Pronunciation or a clear Task 1 chart image).',
        needs_human_review:
          'Recommended for tutor review before drawing final study conclusions.',
        calibrated:
          'Aligned to our internal single-task calibration benchmark (distinct from an official IELTS certificate).',
      },
      criterionWithheldNote:
        'Connect an optional personal Azure Speech key in Settings whenever you want acoustic Pronunciation feedback on recorded audio; an unscored blank is distinct from Band 0.',
      nextStepsHeading: 'Next revision step',
      practiceAgainBtn: 'Revise on study desk',
      practiceAgainSpeakingBtn: 'Practice speaking again',
      practiceAgainMicro:
        'Return to the workspace to apply the criterion suggestions above.',
      openBankBtn: 'Save phrases to Vocabulary & browse prompts',
      openBankMicro:
        'Open your personal Vocabulary Notebook and practice prompt bank.',
      versionsLabel: 'Scoring version details',
      limitationsHeading: 'Evaluation scope notes',
      evidenceSelectBtn: 'Locate in your submission',
      evidenceSelectMicro:
        'Scrolls to and highlights this exact clause in your original response.',
      clearHighlightBtn: 'Clear highlight',
      clearHighlightMicro: 'Returns your submission to normal reading view.',
      evidenceMismatchAlertTitle: 'Unverified quote highlight blocked',
      evidenceMismatchAlertBody:
        'A returned quote did not match your original text verbatim, so highlighting was safely skipped. You can flag this criterion using observable_error.',
      reportWrongBtn: 'Flag inaccurate feedback',
      reportWrongMicro:
        'Helps improve rubric accuracy without automatically altering the displayed band.',
    },
    dispute: {
      dialogTitle: 'Flag Inaccurate Feedback or Quote',
      referenceKindLegend: 'Basis for your feedback',
      kindObservable:
        'Observable issue in this review (quote mismatch, overlooked paragraph, task rule error)',
      kindHumanSame: 'Tutor or examiner score on this exact submission',
      kindSelfReport: 'Prior exam or practice band (reference signal)',
      kindMicrotext:
        'Self-reported prior bands are logged as unverified_dispute and never automatically alter the displayed score.',
      reasonLabel: 'Short summary',
      reasonMicro: 'Example: Quote mismatch in paragraph two or overlooked counter-argument.',
      reportedBandLabel: 'Reference band (optional, 1.0 to 9.0)',
      reportedBandMicro:
        'Logged for quality calibration only; does not overwrite the current band.',
      descriptionLabel: 'Specific details',
      descriptionMicro:
        'Point out the sentence or criterion rationale that looks inaccurate.',
      submitBtn: 'Send feedback',
      cancelBtn: 'Close',
      submitMicro:
        'A receipt ID is shown only after confirmed server storage (HTTP 201).',
      receiptConfirmedPrefix: 'Feedback recorded. Server receipt ID:',
      blockedCapabilityMsg:
        'Feedback intake (disputes.intake) is currently unavailable on the server, so this report could not be sent.',
    },
  },
} as const;
