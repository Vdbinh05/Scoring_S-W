import React, { Suspense } from 'react';
import { QuestionBankView } from '@/features/platform/PlatformViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <QuestionBankView />
    </Suspense>
  );
}
