import React, { Suspense } from 'react';
import { SpeakingResultView } from '@/features/speaking/SpeakingViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <SpeakingResultView />
    </Suspense>
  );
}
