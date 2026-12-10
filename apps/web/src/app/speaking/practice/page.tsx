import React, { Suspense } from 'react';
import { SpeakingPracticeView } from '@/features/speaking/SpeakingViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <SpeakingPracticeView />
    </Suspense>
  );
}
