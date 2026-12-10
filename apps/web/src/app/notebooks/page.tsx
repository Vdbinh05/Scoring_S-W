import React, { Suspense } from 'react';
import { NotebooksView } from '@/features/home/HomeAndLearningViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <NotebooksView />
    </Suspense>
  );
}
