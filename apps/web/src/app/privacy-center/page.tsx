import React, { Suspense } from 'react';
import { PrivacyCenterView } from '@/features/platform/PlatformViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <PrivacyCenterView />
    </Suspense>
  );
}
