import React, { Suspense } from 'react';
import { AuthView } from '@/features/public/PublicAndAuthViews';

export default function Page() {
  return (
    <Suspense fallback={null}>
      <AuthView mode="register" />
    </Suspense>
  );
}
