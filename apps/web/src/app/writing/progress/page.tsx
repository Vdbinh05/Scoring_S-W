import React, { Suspense } from 'react';
import { WritingProgressView } from '@/features/writing/WritingViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <WritingProgressView />
    </Suspense>
  );
}
