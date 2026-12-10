import React, { Suspense } from 'react';
import { WritingTasksView } from '@/features/writing/WritingViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <WritingTasksView />
    </Suspense>
  );
}
