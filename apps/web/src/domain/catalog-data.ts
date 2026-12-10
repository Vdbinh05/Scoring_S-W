/**
 * Clean-room synthetic IELTS Speaking & Writing catalog for LumiBand V3 Rebuild.
 * Combines V2.1 studio tasks/topics AND Current FE's 7 CC0 legacy IDs
 * (wt2-urban-transit-01, wt2-remote-work-02, wt1-municipal-water-01, wt1-community-letter-02, etc.)
 * so both V2.1 routes and legacy FE-11B-01 deep links resolve seamlessly without pretending
 * to be official Cambridge/IDP/BC questions.
 */

import type {
  GtLetterContextDTO,
  SpeakingPart,
  StimulusKind,
  WritingModule,
} from '@/contracts/v2/sw-api-v2.types';

export interface CatalogSpeakingItem {
  readonly id: string;
  readonly version: string;
  readonly part: SpeakingPart;
  readonly partLabel: 'Part 1' | 'Part 2' | 'Part 3';
  readonly category: string;
  readonly forecastTag: string;
  readonly targetBandRange: string;
  readonly title: string;
  readonly prompt: string;
  readonly questions: ReadonlyArray<{
    readonly question_item_id: string;
    readonly position: number;
    readonly text: string;
  }>;
  readonly cueBullets?: ReadonlyArray<string>;
  readonly topicContext?: string;
  readonly illustrativeSample: {
    readonly provenance: 'fixture_sample';
    readonly overallBand: number;
    readonly fc: number;
    readonly lr: number;
    readonly gra: number;
    readonly p: number;
    readonly fcNote: string;
    readonly lrNote: string;
    readonly graNote: string;
    readonly pNote: string;
    readonly transcript: string;
  };
}

export interface CatalogWritingItem {
  readonly id: string;
  readonly version: string;
  readonly task: 'task1' | 'task2';
  readonly module: WritingModule;
  readonly legacyModuleAlias: 'academic' | 'general';
  readonly taskSubtype:
    | 'academic_visual_report'
    | 'gt_letter'
    | 'academic_essay'
    | 'gt_essay';
  readonly categoryLabel: 'Academic Task 1' | 'General Task 1' | 'Writing Task 2';
  readonly subTypeLabel: string;
  readonly title: string;
  readonly prompt: string;
  readonly minWords: number;
  readonly recommendedMinutes: number;
  readonly hasVisual: boolean;
  readonly approvedStimulusId?: string;
  readonly stimulusKind?: StimulusKind;
  readonly chartData?: {
    readonly kind: 'bar' | 'line' | 'table';
    readonly unitLabel: string;
    readonly seriesLabels: ReadonlyArray<string>;
    readonly rows: ReadonlyArray<{
      readonly category: string;
      readonly values: ReadonlyArray<number>;
    }>;
  };
  readonly gtLetterContext?: GtLetterContextDTO;
  readonly sampleReferenceEssay: string;
  readonly illustrativeSample: {
    readonly provenance: 'fixture_sample';
    readonly overallBand: number;
    readonly firstCritCode: 'TA' | 'TR';
    readonly firstCritName: 'Task Achievement' | 'Task Response';
    readonly c1: number;
    readonly cc: number;
    readonly lr: number;
    readonly gra: number;
    readonly c1Note: string;
    readonly ccNote: string;
    readonly lrNote: string;
    readonly graNote: string;
  };
}

export const LUMIBAND_SPEAKING_CATALOG: ReadonlyArray<CatalogSpeakingItem> = [
  {
    id: 'spk-p2-quiet-place-02',
    version: 'v1',
    part: 'part2',
    partLabel: 'Part 2',
    category: 'Places & Lifestyle',
    forecastTag: 'Chủ đề trọng tâm',
    targetBandRange: '6.0 - 8.0',
    title: 'Describe a quiet place you like to spend your time in',
    prompt:
      'Describe a quiet place you like to spend your time in. You should say where it is, how you know about it, what you do there, and explain why you like it.',
    questions: [
      {
        question_item_id: 'spk-p2-quiet-q1',
        position: 1,
        text: 'Describe a quiet place you like to spend your time in. You should say where it is, how you know about it, what you do there, and explain why you like it.',
      },
    ],
    cueBullets: [
      'Where this quiet place is located',
      'How you first discovered it',
      'What you usually do when you go there',
      'And explain why you enjoy spending quiet time in this place',
    ],
    illustrativeSample: {
      provenance: 'fixture_sample',
      overallBand: 6.5,
      fc: 6.5,
      lr: 7.0,
      gra: 6.0,
      p: 6.5,
      fcNote:
        'Mạch kể tự nhiên, triển khai đủ 4 ý trên Cue Card; còn lặp từ nối ở nửa cuối.',
      lrNote:
        'Sử dụng cụm từ miêu tả không gian tự nhiên: tucked away from the noisy main street, clear mental clutter.',
      graNote:
        'Có mệnh đề quan hệ nhưng trượt về thì hiện tại đơn khi kể lại kỷ niệm năm nhất đại học.',
      pNote:
        'Ngữ điệu dễ nghe; lưu ý phân biệt âm cuối vô thanh và hữu thanh ở breath / breathe.',
      transcript:
        "I'd love to talk about a small rooftop reading corner at my university library, which is tucked away from the noisy main street. The first time I found this place was during my freshman exam week. Whenever I feel overwhelmed, I head upstairs to take a deep breath and clear my mental clutter.",
    },
  },
  {
    id: 'spk-p1-neighborhood-01',
    version: 'v1',
    part: 'part1',
    partLabel: 'Part 1',
    category: 'Education & Daily Routine',
    forecastTag: 'Đề nền tảng hay gặp',
    targetBandRange: '5.5 - 7.5',
    title: 'Daily Study Routine & Concentration',
    prompt: 'Do you prefer studying early in the morning or late at night?',
    questions: [
      {
        question_item_id: 'spk-p1-routine-q1',
        position: 1,
        text: 'Do you prefer studying early in the morning or late at night?',
      },
      {
        question_item_id: 'spk-p1-routine-q2',
        position: 2,
        text: 'What helps you stay focused when preparing for an important exam?',
      },
      {
        question_item_id: 'spk-p1-routine-q3',
        position: 3,
        text: 'Has your daily study routine changed compared with a few years ago?',
      },
    ],
    illustrativeSample: {
      provenance: 'fixture_sample',
      overallBand: 6.5,
      fc: 6.5,
      lr: 6.5,
      gra: 6.5,
      p: 6.5,
      fcNote: 'Trả lời trực diện, mở rộng lý do gọn trong 3 câu.',
      lrNote: 'Từ vựng thói quen học tập tự nhiên: peak alertness, block out distractions.',
      graNote: 'Chia đúng cấu trúc so sánh hiện tại và quá khứ.',
      pNote: 'Trọng âm từ đa âm tiết rõ ràng.',
      transcript:
        'I definitely prefer studying early in the morning because my mind is at peak alertness before notifications start coming in.',
    },
  },
  {
    id: 'spk-p1-transport-04',
    version: 'v1',
    part: 'part1',
    partLabel: 'Part 1',
    category: 'Hometown & Daily Life',
    forecastTag: 'Đề tự luyện thực tế',
    targetBandRange: '5.5 - 7.5',
    title: 'Public Transport & Getting Around Your City',
    prompt: 'How do you usually travel to work or university every day?',
    questions: [
      {
        question_item_id: 'spk-p1-trans-q1',
        position: 1,
        text: 'How do you usually travel to work or university every day?',
      },
      {
        question_item_id: 'spk-p1-trans-q2',
        position: 2,
        text: 'Is public transport convenient where you currently live?',
      },
    ],
    illustrativeSample: {
      provenance: 'fixture_sample',
      overallBand: 6.0,
      fc: 6.0,
      lr: 6.5,
      gra: 6.0,
      p: 6.0,
      fcNote: 'Có mở rộng ví dụ tuyến xe điện đô thị.',
      lrNote: 'Dùng tốt cụm rush-hour congestion.',
      graNote: 'Cần chú ý câu điều kiện loại 2 khi nêu mong muốn cải thiện.',
      pNote: 'Nhịp nói ổn định.',
      transcript:
        'Most weekdays I commute by metro because it lets me avoid rush-hour congestion on the ring road.',
    },
  },
  {
    id: 'spk-p3-public-space-03',
    version: 'v1',
    part: 'part3',
    partLabel: 'Part 3',
    category: 'Urban Society & Environment',
    forecastTag: 'Thảo luận học thuật',
    targetBandRange: '6.5 - 8.5',
    title: 'Quiet Public Spaces & Urban Planning',
    prompt:
      'Why is it becoming harder for city residents to find quiet public spaces today?',
    topicContext: 'Urban liveability, public libraries, and green parks',
    questions: [
      {
        question_item_id: 'spk-p3-space-q1',
        position: 1,
        text: 'Why is it becoming harder for city residents to find quiet public spaces today?',
      },
      {
        question_item_id: 'spk-p3-space-q2',
        position: 2,
        text: 'Should municipal governments invest more tax revenue in libraries and parks rather than commercial zones?',
      },
    ],
    illustrativeSample: {
      provenance: 'fixture_sample',
      overallBand: 7.0,
      fc: 7.0,
      lr: 7.0,
      gra: 7.0,
      p: 6.5,
      fcNote: 'Phân tích nguyên nhân - hệ quả mạch lạc theo góc nhìn quy hoạch.',
      lrNote: 'Từ vựng học thuật tốt: commercial densification, acoustic refuge.',
      graNote: 'Kết hợp linh hoạt mệnh đề nhượng bộ và câu bị động.',
      pNote: 'Nhấn giọng tự nhiên ở các luận điểm đối lập.',
      transcript:
        'Rapid commercial densification means almost every square metre of city centres is monetised, leaving very few acoustic refuges such as community libraries.',
    },
  },
];

export const LUMIBAND_WRITING_CATALOG: ReadonlyArray<CatalogWritingItem> = [
  {
    id: 'wt2-urban-transit-01',
    version: 'v1',
    task: 'task2',
    module: 'academic',
    legacyModuleAlias: 'academic',
    taskSubtype: 'academic_essay',
    categoryLabel: 'Writing Task 2',
    subTypeLabel: 'Discussion & Opinion',
    title: 'Urban Highway Widening vs. Electrified Rail & Bus Rapid Transit',
    prompt:
      '[Synthetic Practice Item] Many municipal governments allocate most transport funding to widening urban highways, whereas others argue that electrified rail and bus rapid transit deserve priority. Discuss both views and give your own opinion. Write at least 250 words.',
    minWords: 250,
    recommendedMinutes: 40,
    hasVisual: false,
    sampleReferenceEssay:
      'In rapidly expanding metropolitan areas, transport budgets face competing demands between road expansion and high-capacity public transit. While highway widening offers short-term relief for private motorists, I contend that prioritising electrified rail and bus rapid transit delivers far more durable economic and environmental benefits.\n\nProponents of wider urban highways point out that private vehicles and freight trucks remain indispensable for outer-suburban commuters and logistics chains. Expanding bottlenecks on ring roads can temporarily cut travel times where rail networks do not yet reach.\n\nNevertheless, decades of urban planning show that induced demand quickly fills newly added lanes, reproducing congestion within a few years. By contrast, dedicated rail corridors and bus rapid transit move thousands of passengers per hour with minimal per-capita emissions, making cities cleaner and more accessible for students and workers alike.\n\nIn conclusion, although targeted road maintenance remains necessary, municipal budgets should overwhelmingly favour electrified mass transit to secure sustainable urban mobility.',
    illustrativeSample: {
      provenance: 'fixture_sample',
      overallBand: 7.0,
      firstCritCode: 'TR',
      firstCritName: 'Task Response',
      c1: 7.0,
      cc: 7.5,
      lr: 7.0,
      gra: 6.5,
      c1Note:
        'Bàn luận cân bằng cả hai quan điểm và giữ lập trường nghiêng về giao thông công cộng xuyên suốt.',
      ccNote: 'Bố cục 4 đoạn rõ nét; câu chủ đề định hướng lập luận mạch lạc.',
      lrNote: 'Collocations học thuật chuẩn xác: induced demand, dedicated rail corridors.',
      graNote: 'Đa dạng câu phức; có thể mở rộng thêm ví dụ cụ thể ở đoạn thân bài 1.',
    },
  },
  {
    id: 'wrt-t1-acad-bar',
    version: 'v1',
    task: 'task1',
    module: 'academic',
    legacyModuleAlias: 'academic',
    taskSubtype: 'academic_visual_report',
    categoryLabel: 'Academic Task 1',
    subTypeLabel: 'Bar Chart',
    title: 'Weekly Independent Study Hours Across Four University Faculties (2015 vs 2025)',
    prompt:
      'The bar chart compares the average number of hours per week spent on independent study by undergraduates across four faculties (Engineering, Humanities, Business, and Medicine) in 2015 and 2025. Summarise the information by selecting and reporting the main features, and make comparisons where relevant.',
    minWords: 150,
    recommendedMinutes: 20,
    hasVisual: true,
    stimulusKind: 'bar_chart',
    chartData: {
      kind: 'bar',
      unitLabel: 'Giờ tự học trung bình / tuần',
      seriesLabels: ['2015', '2025'],
      rows: [
        { category: 'Medicine', values: [32, 38] },
        { category: 'Engineering', values: [24, 33] },
        { category: 'Humanities', values: [27, 31] },
        { category: 'Business', values: [19, 24] },
      ],
    },
    sampleReferenceEssay:
      'The bar chart illustrates changes in the average weekly hours devoted to self-study by university students across four academic disciplines between 2015 and 2025.\n\nOverall, independent study hours rose across every faculty over the ten-year period, with Medicine consistently recording the highest figures and Business remaining the lowest despite notable growth.\n\nIn 2015, medical undergraduates spent 32 hours per week studying independently, outpacing Humanities (27 hours) and Engineering (24 hours). Over the following decade, Medicine climbed further to a peak of 38 hours, while Engineering experienced the sharpest surge of 9 hours to reach 33 hours, overtaking Humanities at 31 hours.\n\nMeanwhile, Business students logged 19 hours of weekly self-study in 2015 and increased their commitment by 5 hours to 24 hours in 2025, matching the 2015 level of Engineering.',
    illustrativeSample: {
      provenance: 'fixture_sample',
      overallBand: 7.0,
      firstCritCode: 'TA',
      firstCritName: 'Task Achievement',
      c1: 7.0,
      cc: 7.0,
      lr: 7.0,
      gra: 7.0,
      c1Note: 'Nêu bật rõ đoạn Overview xu hướng tăng ở cả 4 khoa và bước vượt lên của Engineering.',
      ccNote: 'Phân nhóm số liệu hợp lý theo nhóm dẫn đầu và nhóm tăng trưởng.',
      lrNote: 'Từ vựng mô tả xu hướng chính xác: sharpest surge, outpacing, logged.',
      graNote: 'Sử dụng mệnh đề phân từ và cấu trúc so sánh số liệu mượt mà.',
    },
  },
  {
    id: 'wt1-municipal-water-01',
    version: 'v1',
    task: 'task1',
    module: 'academic',
    legacyModuleAlias: 'academic',
    taskSubtype: 'academic_visual_report',
    categoryLabel: 'Academic Task 1',
    subTypeLabel: 'Numeric Table',
    title: 'Annual Municipal Water Usage Across Three Sectors (2005 - 2025)',
    prompt:
      '[Synthetic Practice Item] The synthetic table and uploaded chart show annual municipal water usage (in million cubic metres) across Residential, Agricultural, and Industrial sectors in a coastal city between 2005 and 2025. Summarise the main features and make comparisons where relevant. Write at least 150 words.',
    minWords: 150,
    recommendedMinutes: 20,
    hasVisual: true,
    stimulusKind: 'table',
    chartData: {
      kind: 'table',
      unitLabel: 'Triệu m3 / năm',
      seriesLabels: ['2005', '2015', '2025'],
      rows: [
        { category: 'Residential', values: [110, 145, 182] },
        { category: 'Agricultural', values: [160, 142, 125] },
        { category: 'Industrial', values: [95, 128, 154] },
      ],
    },
    sampleReferenceEssay:
      'The table compares annual water consumption, measured in million cubic metres, across three economic sectors in a coastal city in 2005, 2015, and 2025.\n\nOverall, Residential and Industrial water usage expanded steadily over the twenty-year span, whereas Agricultural demand declined, causing Residential consumption to overtake Agriculture as the largest user by 2015.\n\nIn 2005, Agriculture accounted for the highest demand at 160 million cubic metres, well ahead of Residential (110) and Industrial (95) sectors. Over the next two decades, however, Agricultural usage dropped progressively to 142 in 2015 and 125 in 2025.\n\nConversely, Residential water demand climbed sharply to 145 in 2015 and peaked at 182 million cubic metres in 2025. Industrial usage followed a similar upward trajectory, rising from 95 to 154 million cubic metres over the same period.',
    illustrativeSample: {
      provenance: 'fixture_sample',
      overallBand: 7.0,
      firstCritCode: 'TA',
      firstCritName: 'Task Achievement',
      c1: 7.0,
      cc: 7.0,
      lr: 7.0,
      gra: 7.0,
      c1Note: 'Tóm tắt chính xác sự đổi ngôi giữa khu vực Dân cư và Nông nghiệp.',
      ccNote: 'Liên kết đối lập rõ ràng giữa nhóm tăng và nhóm giảm.',
      lrNote: 'Diễn đạt số liệu tự nhiên, không liệt kê máy móc.',
      graNote: 'Kiểm soát tốt mệnh đề quan hệ rút gọn và trạng từ chỉ mức độ.',
    },
  },
  {
    // Backend registry at e790551: services/scoring/visual_grounding.py.
    id: 'acad-solar-bar-2018-2024-v1',
    version: 'v1',
    task: 'task1',
    module: 'academic',
    legacyModuleAlias: 'academic',
    taskSubtype: 'academic_visual_report',
    categoryLabel: 'Academic Task 1',
    subTypeLabel: 'Bar Chart',
    title: 'Household Solar Adoption (%) 2018–2024',
    prompt: 'The bar chart compares household solar adoption (%) across three regions in 2018, 2021, and 2024. Summarise the main features and make comparisons.',
    minWords: 150,
    recommendedMinutes: 20,
    hasVisual: true,
    approvedStimulusId: 'acad-solar-bar-2018-2024-v1',
    stimulusKind: 'bar_chart',
    chartData: {
      kind: 'bar',
      unitLabel: 'Tỷ lệ hộ gia đình (%)',
      seriesLabels: ['2018', '2021', '2024'],
      rows: [
        { category: 'North Coast', values: [12, 24, 39] },
        { category: 'Central Valley', values: [18, 29, 44] },
        { category: 'Highland Basin', values: [7, 9, 14] },
      ],
    },
    sampleReferenceEssay:
      'The chart shows the percentage of households adopting solar power across three regions. Adoption rose in all three regions, with Central Valley leading throughout. North Coast rose from 12% to 39%, while Highland Basin increased from 7% to 14%. Central Valley finished at 44%, five percentage points ahead of North Coast.',
    illustrativeSample: {
      provenance: 'fixture_sample',
      overallBand: 7.0,
      firstCritCode: 'TA',
      firstCritName: 'Task Achievement',
      c1: 7.0,
      cc: 7.0,
      lr: 7.0,
      gra: 7.0,
      c1Note: 'Đoạn minh họa nêu xu hướng chung và thứ hạng theo dữ liệu biểu đồ.',
      ccNote: 'So sánh các vùng sau phần tổng quan.',
      lrNote: 'Dùng từ chỉ tỷ lệ và thay đổi chính xác.',
      graNote: 'Dùng câu so sánh đơn giản để làm rõ chênh lệch.',
    },
  },
  {
    id: 'wt1-community-letter-02',
    version: 'v1',
    task: 'task1',
    module: 'general_training',
    legacyModuleAlias: 'general',
    taskSubtype: 'gt_letter',
    categoryLabel: 'General Task 1',
    subTypeLabel: 'Formal Letter',
    title: 'Requesting Evening Opening Hours at the Local Public Library',
    prompt:
      '[Synthetic Practice Item] Your local public library currently closes at 5:00 PM on weekdays. Write a letter to the library director explaining why evening hours would benefit adult learners, suggesting a practical schedule, and offering volunteer support. Write at least 150 words.',
    minWords: 150,
    recommendedMinutes: 20,
    hasVisual: false,
    gtLetterContext: {
      purpose: 'Propose weekday evening opening hours for adult learners and offer volunteer assistance',
      expected_register: 'formal',
      required_bullets: [
        'Explain why closing at 5:00 PM prevents working adults and university students from studying there',
        'Suggest a practical evening timetable for selected weekdays',
        'Offer volunteer assistance to help manage the reading room',
      ],
    },
    sampleReferenceEssay:
      'Dear Director,\n\nI am writing as a long-standing library member to respectfully propose extending weekday opening hours beyond the current 5:00 PM closing time.\n\nMany full-time employees and evening-class students in our district finish work after 5:30 PM, which prevents them from borrowing reference materials or using the quiet reading hall for exam preparation.\n\nTo keep operating costs manageable, the library could pilot extended hours until 8:30 PM on Tuesdays and Thursdays. Concentrating evening access on two weekdays would serve adult learners while limiting staffing expenses.\n\nIn addition, several members of our neighbourhood study group, myself included, would be glad to volunteer at the return desk and assist with shelving books during those evening sessions.\n\nThank you for considering this proposal for our community.\n\nYours faithfully,\nMinh Anh Nguyen',
    illustrativeSample: {
      provenance: 'fixture_sample',
      overallBand: 7.0,
      firstCritCode: 'TA',
      firstCritName: 'Task Achievement',
      c1: 7.0,
      cc: 7.0,
      lr: 7.0,
      gra: 7.0,
      c1Note: 'Triển khai trọn vẹn 3 ý bắt buộc với sắc thái thư trang trọng (Formal) nhất quán.',
      ccNote: 'Mỗi ý nằm trong một đoạn ngắn rõ mục đích giao tiếp.',
      lrNote: 'Ngôn ngữ đề xuất lịch sự, chuẩn mực: pilot extended hours, keep operating costs manageable.',
      graNote: 'Cấu trúc giả định và mệnh đề mục đích chuẩn xác.',
    },
  },
  {
    id: 'wt2-remote-work-02',
    version: 'v1',
    task: 'task2',
    module: 'general_training',
    legacyModuleAlias: 'general',
    taskSubtype: 'gt_essay',
    categoryLabel: 'Writing Task 2',
    subTypeLabel: 'Outweigh Essay',
    title: 'Full-Time Remote Work & Local Communities',
    prompt:
      '[Synthetic Practice Item] Full-time remote work allows employees to live far from business districts. To what extent do the benefits of this trend for local communities outweigh the drawbacks? Write at least 250 words.',
    minWords: 250,
    recommendedMinutes: 40,
    hasVisual: false,
    sampleReferenceEssay:
      'The widespread adoption of full-time remote work has enabled many professionals to relocate from central business districts to smaller towns and residential suburbs. While this shift can strain housing affordability in popular towns, I believe its social and economic advantages for local communities substantially outweigh the downsides.\n\nAdmittedly, an influx of higher-earning remote workers can push up rents in previously inexpensive neighbourhoods, creating pressure on long-term residents and small service businesses.\n\nHowever, year-round spending by remote employees revitalises neighbourhood cafes, co-working libraries, and local markets that once sat empty on weekdays. Furthermore, eliminating two-hour daily commutes gives parents and young professionals more time to participate in community volunteering, sports clubs, and local schools.\n\nIn conclusion, provided local councils plan housing supply responsibly, remote work strengthens both the economy and social fabric of residential communities.',
    illustrativeSample: {
      provenance: 'fixture_sample',
      overallBand: 7.0,
      firstCritCode: 'TR',
      firstCritName: 'Task Response',
      c1: 7.0,
      cc: 7.0,
      lr: 7.0,
      gra: 7.0,
      c1Note: 'Đặt rõ cán cân lợi ích vượt trội so với hạn chế ngay từ mở bài tới kết bài.',
      ccNote: 'Liên kết nhượng bộ Admittedly - However rõ ràng.',
      lrNote: 'Từ vựng đời sống cộng đồng tự nhiên: revitalises, social fabric, housing affordability.',
      graNote: 'Câu điều kiện đảo Provided... và mệnh đề danh ngữ chính xác.',
    },
  },
  {
    id: 'wrt-t2-public-health',
    version: 'v1',
    task: 'task2',
    module: 'academic',
    legacyModuleAlias: 'academic',
    taskSubtype: 'academic_essay',
    categoryLabel: 'Writing Task 2',
    subTypeLabel: 'Discussion & Opinion',
    title: 'Government Policy vs. Individual Responsibility for Public Health',
    prompt:
      'Some people believe that governments should take primary responsibility for improving public health through regulations and public facilities, while others think individuals must manage their own diet and lifestyle. Discuss both views and give your own opinion.',
    minWords: 250,
    recommendedMinutes: 40,
    hasVisual: false,
    sampleReferenceEssay:
      'In contemporary society, rising healthcare costs have sparked intense debate over who bears primary responsibility for public wellbeing. While some argue that state policies play the decisive role, others contend that personal lifestyle choices matter far more. In my view, sustainable public health requires structural government action paired with daily individual commitment.\n\nOn the one hand, only national and municipal authorities can regulate food labelling, limit industrial air pollution, and fund accessible parks and sports centres. Without clean air and affordable nutritious food, individual willpower alone is severely constrained.\n\nOn the other hand, even when cities provide free parks and clear nutritional warnings, citizens must actively choose balanced meals, regular exercise, and adequate sleep in their daily routines.\n\nIn conclusion, public health policy and personal responsibility are complementary rather than mutually exclusive: governments must build a healthy environment so individuals can sustain healthy habits.',
    illustrativeSample: {
      provenance: 'fixture_sample',
      overallBand: 7.0,
      firstCritCode: 'TR',
      firstCritName: 'Task Response',
      c1: 7.0,
      cc: 7.5,
      lr: 7.0,
      gra: 6.5,
      c1Note: 'Bàn luận cân bằng hai chiều và chốt luận điểm phối hợp thuyết phục.',
      ccNote: 'Mạch đoạn rõ nét, chuyển ý mượt mà.',
      lrNote: 'Collocations học thuật chuẩn xác: structural government action, mutually exclusive.',
      graNote: 'Có đảo ngữ Only national... và mệnh đề điều kiện rõ nghĩa.',
    },
  },
];

export interface LocalDailyGoalItem {
  readonly id: string;
  readonly label: string;
  readonly tag: string;
  readonly done: boolean;
}

export const DEFAULT_LOCAL_DAILY_GOALS: ReadonlyArray<LocalDailyGoalItem> = [
  {
    id: 'goal-spk-1',
    label: 'Thu âm 1 câu trả lời Speaking Part 1 hoặc Cue Card Part 2',
    tag: '15 phút',
    done: false,
  },
  {
    id: 'goal-wrt-1',
    label: 'Viết dàn ý hoặc hoàn thành 1 bài Writing có đếm giờ',
    tag: '25 phút',
    done: false,
  },
  {
    id: 'goal-nb-1',
    label: 'Lưu ít nhất 1 lỗi ngữ pháp hoặc cụm từ học thuật vào Sổ tay trên thiết bị này',
    tag: '5 phút',
    done: false,
  },
];

export interface WeeklyPlanSlot {
  readonly id: string;
  readonly day: string;
  readonly skill: 'speaking' | 'writing';
  readonly focus: string;
  readonly detail: string;
  readonly targetHref: string;
}

export const RULE_BASED_WEEKLY_PLAN: ReadonlyArray<WeeklyPlanSlot> = [
  {
    id: 'mon',
    day: 'Thứ Hai',
    skill: 'speaking',
    focus: 'Phản xạ câu ngắn Part 1',
    detail: 'Tập trả lời 3 câu chủ đề thói quen học tập trong 25-35 giây mỗi câu.',
    targetHref: '/speaking/practice?topic=spk-p1-neighborhood-01',
  },
  {
    id: 'tue',
    day: 'Thứ Ba',
    skill: 'writing',
    focus: 'Academic Task 1 - Đọc biểu đồ & Overview',
    detail: 'Viết 160 từ phân tích biểu đồ cột giờ tự học của sinh viên 4 khoa.',
    targetHref: '/writing/editor?task=task1&module=academic&prompt=wrt-t1-acad-bar',
  },
  {
    id: 'wed',
    day: 'Thứ Tư',
    skill: 'speaking',
    focus: 'Part 2 Cue Card - Lập dàn ý 60 giây',
    detail: 'Ghi nhanh 5 từ khóa trên giấy nháp rồi nói liền mạch 90-120 giây.',
    targetHref: '/speaking/practice?topic=spk-p2-quiet-place-02',
  },
  {
    id: 'thu',
    day: 'Thứ Năm',
    skill: 'writing',
    focus: 'Writing Task 2 - Lập luận hai chiều',
    detail: 'Viết bài 260 từ về ưu tiên ngân sách giao thông công cộng.',
    targetHref: '/writing/editor?task=task2&module=academic&prompt=wt2-urban-transit-01',
  },
  {
    id: 'fri',
    day: 'Thứ Sáu',
    skill: 'speaking',
    focus: 'Thảo luận học thuật Part 3 hoặc Đề tự tạo',
    detail: 'Tự nhập 1 câu hỏi giáo viên giao và kiểm tra độ mạch lạc.',
    targetHref: '/speaking/custom',
  },
  {
    id: 'sat',
    day: 'Cuối Tuần',
    skill: 'writing',
    focus: 'Ôn Sổ tay lỗi sai & Viết lại bản nâng cấp v2',
    detail: 'Mở một báo cáo đã chấm, đối chiếu trích dẫn và viết bản sửa bài v2.',
    targetHref: '/notebooks',
  },
];

export interface LocalMistakeNote {
  readonly id: string;
  readonly skill: 'speaking' | 'writing';
  readonly criterion: string;
  readonly sourceTitle: string;
  readonly beforeQuote: string;
  readonly upgradedSuggestion: string;
  readonly note: string;
  readonly practiced: boolean;
  readonly isStarterSample?: boolean;
}

export interface LocalVocabNote {
  readonly id: string;
  readonly topic: string;
  readonly phrase: string;
  readonly meaningVi: string;
  readonly exampleEn: string;
  readonly mastered: boolean;
  readonly isStarterSample?: boolean;
}

export const STARTER_MISTAKE_NOTES: ReadonlyArray<LocalMistakeNote> = [
  {
    id: 'sample-mistake-1',
    skill: 'speaking',
    criterion: 'GRA',
    sourceTitle: 'Mẫu tham khảo · Quiet place (Part 2)',
    beforeQuote: 'First time I find this place is during my freshman exam week.',
    upgradedSuggestion:
      'The first time I stumbled upon this spot was during my freshman finals week.',
    note: 'Kể lại kỷ niệm đã kết thúc ở năm nhất đại học cần lùi động từ về Quá khứ đơn.',
    practiced: false,
    isStarterSample: true,
  },
  {
    id: 'sample-mistake-2',
    skill: 'writing',
    criterion: 'CC',
    sourceTitle: 'Mẫu tham khảo · Urban Transit (Task 2)',
    beforeQuote: 'Widening roads helps cars. Public rail is cleaner for cities.',
    upgradedSuggestion:
      'While widening highways offers temporary relief for motorists, electrified rail delivers far more durable reductions in congestion and emissions.',
    note: 'Nối hai mệnh đề đối lập bằng While... giúp tăng điểm Coherence & Cohesion và GRA.',
    practiced: false,
    isStarterSample: true,
  },
];

export const STARTER_VOCAB_NOTES: ReadonlyArray<LocalVocabNote> = [
  {
    id: 'sample-vocab-1',
    topic: 'Urban Planning',
    phrase: 'induced traffic demand',
    meaningVi: 'nhu cầu giao thông phát sinh thêm ngay sau khi mở rộng đường',
    exampleEn:
      'Decades of transport research show that induced traffic demand quickly fills newly added highway lanes.',
    mastered: false,
    isStarterSample: true,
  },
  {
    id: 'sample-vocab-2',
    topic: 'Places & Focus',
    phrase: 'tucked away from noisy thoroughfares',
    meaningVi: 'nằm yên tĩnh tách biệt khỏi các trục đường ồn ào',
    exampleEn:
      'The rooftop reading room is tucked away from noisy thoroughfares, making it ideal for deep revision.',
    mastered: false,
    isStarterSample: true,
  },
];

export function findSpeakingCatalogById(
  id: string | null | undefined,
): CatalogSpeakingItem | undefined {
  if (!id) return undefined;
  return LUMIBAND_SPEAKING_CATALOG.find((item) => item.id === id);
}

export function findWritingCatalogById(
  id: string | null | undefined,
): CatalogWritingItem | undefined {
  if (!id) return undefined;
  return LUMIBAND_WRITING_CATALOG.find((item) => item.id === id);
}
