import React, { Suspense } from 'react';
import { WritingOverviewOrLegacyEditorRoute } from '@/features/writing/WritingViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <WritingOverviewOrLegacyEditorRoute />
    </Suspense>
  );
}
