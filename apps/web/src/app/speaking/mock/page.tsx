import React, { Suspense } from 'react';
import { SpeakingFullExamView } from '@/features/speaking/SpeakingViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <SpeakingFullExamView />
    </Suspense>
  );
}
