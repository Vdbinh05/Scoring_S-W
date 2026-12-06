import type { Metadata } from 'next';
import React from 'react';
import './globals.css';
import { AppShell } from '@/components/AppShell';
import { LabProvider } from '@/components/LabProvider';

export const metadata: Metadata = {
  title: 'IELTS AI Lab | Speaking & Writing Study Desk',
  description:
    'Bilingual Vietnamese and English IELTS Speaking and Writing practice workspace on sw-api-v1.',
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="vi" suppressHydrationWarning>
      <head>
        <meta name="color-scheme" content="light dark" />
        <meta name="text-scale" content="scale" />
      </head>
      <body>
        <LabProvider>
          <AppShell>{children}</AppShell>
        </LabProvider>
      </body>
    </html>
  );
}
