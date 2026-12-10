import React, { Suspense } from 'react';
import { SupportingPublicView } from '@/features/public/PublicAndAuthViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <SupportingPublicView pageKey="features-speaking" />
    </Suspense>
  );
}
