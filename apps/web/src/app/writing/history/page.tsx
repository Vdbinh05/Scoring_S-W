import React, { Suspense } from 'react';
import { WritingHistoryView } from '@/features/writing/WritingViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <WritingHistoryView />
    </Suspense>
  );
}
