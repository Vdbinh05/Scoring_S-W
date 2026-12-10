import React, { Suspense } from 'react';
import { AdminProvidersGateView } from '@/features/platform/PlatformViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <AdminProvidersGateView />
    </Suspense>
  );
}
