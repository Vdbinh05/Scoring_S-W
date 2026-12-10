import type { BandScore, CustomPracticeAssessmentHistoryItemV2 } from '@/contracts/v2/sw-api-v2.types';

type ScoredHistory = CustomPracticeAssessmentHistoryItemV2 & { overall_estimate: BandScore };

function timeOf(attempt: ScoredHistory): number {
  const time = Date.parse(attempt.materialized_at ?? attempt.created_at);
  return Number.isFinite(time) ? time : 0;
}

export function eligibleProgress(
  history: ReadonlyArray<CustomPracticeAssessmentHistoryItemV2>,
  skill: CustomPracticeAssessmentHistoryItemV2['skill'],
  includeLiveResults: boolean,
): ScoredHistory[] {
  if (!includeLiveResults) return [];
  const candidates = history.filter((item): item is ScoredHistory =>
    item.skill === skill && item.job_state === 'succeeded'
    && (item.quality === 'provisional' || item.quality === 'calibrated')
    && typeof item.overall_estimate === 'number' && item.overall_estimate >= 1 && item.overall_estimate <= 9
    && item.overall_estimate * 2 % 1 === 0
    && item.assessment_scope !== 'single_question',
  );
  candidates.sort((a, b) => timeOf(b) - timeOf(a) || a.assessment_id.localeCompare(b.assessment_id));
  const seen = new Set<string>();
  return candidates.filter((item) => {
    if (seen.has(item.submission_id)) return false;
    seen.add(item.submission_id);
    return true;
  });
}
