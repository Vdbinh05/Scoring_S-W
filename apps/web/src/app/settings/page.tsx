import React, { Suspense } from 'react';
import { ProvidersAndByokView } from '@/features/platform/PlatformViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <ProvidersAndByokView />
    </Suspense>
  );
}
