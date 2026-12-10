import React, { Suspense } from 'react';
import { WritingCustomView } from '@/features/writing/WritingViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <WritingCustomView />
    </Suspense>
  );
}
