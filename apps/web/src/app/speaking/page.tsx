import React, { Suspense } from 'react';
import { SpeakingOverviewOrLegacyPracticeRoute } from '@/features/speaking/SpeakingViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <SpeakingOverviewOrLegacyPracticeRoute />
    </Suspense>
  );
}
