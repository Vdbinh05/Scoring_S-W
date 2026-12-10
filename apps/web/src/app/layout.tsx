import type { Metadata } from 'next';
import localFont from 'next/font/local';
import React from 'react';
import { LumiBandProvider } from '@/components/lumiband/LumiBandProvider';
import '@/styles/lumiband.css';

const beVietnamPro = localFont({
  src: [
    {
      path: '../styles/fonts/BeVietnamPro-Regular.ttf',
      weight: '400',
      style: 'normal',
    },
    {
      path: '../styles/fonts/BeVietnamPro-SemiBold.ttf',
      weight: '600',
      style: 'normal',
    },
    {
      path: '../styles/fonts/BeVietnamPro-Bold.ttf',
      weight: '700',
      style: 'normal',
    },
    {
      path: '../styles/fonts/BeVietnamPro-ExtraBold.ttf',
      weight: '800',
      style: 'normal',
    },
  ],
  variable: '--font-be-vietnam',
  display: 'swap',
});

const sourceSerif4 = localFont({
  src: '../styles/fonts/SourceSerif4-Variable.ttf',
  variable: '--font-source-serif',
  display: 'swap',
});

const iconDirectory = '/lumiband/assets/icons';

export const metadata: Metadata = {
  icons: {
    icon: [16, 32, 48, 192, 512].map((size) => ({
      url: `${iconDirectory}/mimi-icon-${size}.png`,
      sizes: `${size}x${size}`,
      type: 'image/png',
    })),
    apple: { url: `${iconDirectory}/mimi-apple-touch.png`, sizes: '180x180' },
  },
  title: 'LumiBand | Không Gian Tự Luyện IELTS Speaking & Writing',
  description:
    'Xưởng học cá nhân IELTS Speaking & Writing cùng cáo nhỏ Mimi: hai phòng học tách biệt, nhận xét gắn bằng chứng từng câu chữ và lưu nháp an toàn trên thiết bị.',
};

export default function RootLayout({
  children,
}: {
  readonly children: React.ReactNode;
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
        <LumiBandProvider>{children}</LumiBandProvider>
      </body>
    </html>
  );
}
