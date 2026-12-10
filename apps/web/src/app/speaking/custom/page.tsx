import React, { Suspense } from 'react';
import { SpeakingCustomView } from '@/features/speaking/SpeakingViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <SpeakingCustomView />
    </Suspense>
  );
}
