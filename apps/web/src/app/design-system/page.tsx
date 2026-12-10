import React, { Suspense } from 'react';
import { DesignSystemDevView } from '@/features/platform/PlatformViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <DesignSystemDevView />
    </Suspense>
  );
}
