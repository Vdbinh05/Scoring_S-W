import React, { Suspense } from 'react';
import { SpeakingProgressView } from '@/features/speaking/SpeakingViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <SpeakingProgressView />
    </Suspense>
  );
}
