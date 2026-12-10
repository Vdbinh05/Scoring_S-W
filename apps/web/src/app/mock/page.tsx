import React, { Suspense } from 'react';
import { SkillMockChooserView } from '@/features/home/HomeAndLearningViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <SkillMockChooserView />
    </Suspense>
  );
}
