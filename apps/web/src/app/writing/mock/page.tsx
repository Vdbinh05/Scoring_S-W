import React, { Suspense } from 'react';
import { WritingFullExamView } from '@/features/writing/WritingViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <WritingFullExamView />
    </Suspense>
  );
}
