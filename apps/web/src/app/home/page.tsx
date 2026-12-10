import React, { Suspense } from 'react';
import { LearningHomeView } from '@/features/home/HomeAndLearningViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <LearningHomeView />
    </Suspense>
  );
}
