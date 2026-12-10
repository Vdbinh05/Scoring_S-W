import React, { Suspense } from 'react';
import { WritingSplitEditorView } from '@/features/writing/WritingViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <WritingSplitEditorView />
    </Suspense>
  );
}
