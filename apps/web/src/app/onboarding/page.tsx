import React, { Suspense } from 'react';
import { OnboardingView } from '@/features/home/HomeAndLearningViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <OnboardingView />
    </Suspense>
  );
}
