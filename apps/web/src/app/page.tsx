import React, { Suspense } from 'react';
import { LandingView } from '@/features/public/PublicAndAuthViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <LandingView />
    </Suspense>
  );
}
