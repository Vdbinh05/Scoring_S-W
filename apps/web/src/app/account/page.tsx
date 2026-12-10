import React, { Suspense } from 'react';
import { AccountAndA11yView } from '@/features/platform/PlatformViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <AccountAndA11yView />
    </Suspense>
  );
}
