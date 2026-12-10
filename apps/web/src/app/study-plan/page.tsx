import React, { Suspense } from 'react';
import { StudyPlanView } from '@/features/home/HomeAndLearningViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <StudyPlanView />
    </Suspense>
  );
}
