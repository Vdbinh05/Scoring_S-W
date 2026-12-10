import { PHASE_PRODUCTION_BUILD } from 'next/constants.js';

function validateProductionConfig() {
  const mode = process.env.NEXT_PUBLIC_API_MODE?.trim().toLowerCase() || 'live';
  const version = process.env.NEXT_PUBLIC_API_VERSION?.trim().toLowerCase() || 'v2';
  const profile = process.env.NEXT_PUBLIC_API_PROFILE?.trim() || 'custom-practice-v1';
  if (version !== 'v2') throw new Error('LumiBand requires NEXT_PUBLIC_API_VERSION=v2.');
  if (profile !== 'custom-practice-v1') {
    throw new Error('Production LumiBand requires NEXT_PUBLIC_API_PROFILE=custom-practice-v1.');
  }
  if (mode === 'fixture' && process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E === '1') return;
  if (mode !== 'live') throw new Error('Production builds require live API mode.');
  const upstream = process.env.SW_API_UPSTREAM_ORIGIN?.trim();
  const baseUrl = process.env.NEXT_PUBLIC_API_BASE_URL?.trim();
  if (!upstream && (!baseUrl || baseUrl === '/')) {
    throw new Error('Configure SW_API_UPSTREAM_ORIGIN or NEXT_PUBLIC_API_BASE_URL for the live API.');
  }
  for (const value of [upstream, baseUrl]) {
    if (!value || value === '/') continue;
    const url = new URL(value);
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) {
      throw new Error('Live API URLs must use HTTP(S) with no embedded credentials, query or fragment.');
    }
  }
}

/** @type {import('next').NextConfig} */
const nextConfig = {
  distDir: process.env.NEXT_DIST_DIR || '.next',
  devIndicators: false,
  allowedDevOrigins: ['127.0.0.1', 'localhost'],
  reactStrictMode: true,
  poweredByHeader: false,
  env: {
    NEXT_PUBLIC_ENABLE_FIXTURE_E2E:
      process.env.NEXT_PUBLIC_ENABLE_FIXTURE_E2E ?? '0',
  },
  async headers() {
    return [
      {
        source: '/:path*',
        headers: [
          { key: 'X-Content-Type-Options', value: 'nosniff' },
          { key: 'X-Frame-Options', value: 'DENY' },
          { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
          {
            key: 'Permissions-Policy',
            value: 'camera=(), geolocation=(), microphone=(self)',
          },
          {
            key: 'Content-Security-Policy',
            value: "frame-ancestors 'none'; object-src 'none'; base-uri 'self'",
          },
        ],
      },
    ];
  },
  async rewrites() {
    const upstream = (process.env.SW_API_UPSTREAM_ORIGIN || '').trim().replace(/\/+$/, '');
    if (!upstream) {
      return [];
    }
    return [
      {
        source: '/api/v1/:path*',
        destination: `${upstream}/api/v1/:path*`,
      },
      {
        source: '/api/v2/:path*',
        destination: `${upstream}/api/v2/:path*`,
      },
    ];
  },
};

export default function configure(phase) {
  if (phase === PHASE_PRODUCTION_BUILD) validateProductionConfig();
  return nextConfig;
}
