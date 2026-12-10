import React, { Suspense } from 'react';
import { SpeakingHistoryView } from '@/features/speaking/SpeakingViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <SpeakingHistoryView />
    </Suspense>
  );
}
