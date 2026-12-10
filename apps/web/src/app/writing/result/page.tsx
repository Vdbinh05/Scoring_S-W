import React, { Suspense } from 'react';
import { WritingResultView } from '@/features/writing/WritingViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <WritingResultView />
    </Suspense>
  );
}
