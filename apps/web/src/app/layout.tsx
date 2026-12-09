import type { Metadata } from 'next';
import { Be_Vietnam_Pro, Source_Serif_4 } from 'next/font/google';
import React from 'react';
import './globals.css';
import { AppShell } from '@/components/AppShell';
import { LabProvider } from '@/components/LabProvider';

const beVietnamPro = Be_Vietnam_Pro({
  subsets: ['latin', 'vietnamese'],
  weight: ['400', '500', '600', '700'],
  variable: '--font-be-vietnam',
  display: 'swap',
});

const sourceSerif4 = Source_Serif_4({
  subsets: ['latin', 'vietnamese'],
  weight: ['400', '600'],
  variable: '--font-source-serif',
  display: 'swap',
});

export const metadata: Metadata = {
  title: 'IELTS AI Lab | Personal Speaking & Writing Studio',
  description:
    'Bilingual Vietnamese and English personal IELTS Speaking and Writing practice studio on sw-api-v1.',
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html
      lang="vi"
      className={`${beVietnamPro.variable} ${sourceSerif4.variable}`}
      suppressHydrationWarning
    >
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
