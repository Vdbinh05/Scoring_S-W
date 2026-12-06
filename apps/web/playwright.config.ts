import { defineConfig, devices } from '@playwright/test';

const fixturePort = Number(process.env.PW_FIXTURE_PORT || 3120);
const liveSmokePort = Number(process.env.PW_LIVE_PORT || 3121);

export default defineConfig({
  testDir: './tests/e2e',
  fullyParallel: false,
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  workers: 1,
  reporter: 'list',
  timeout: 45_000,
  use: {
    trace: 'off', // Never persist traces containing cookies or submission bodies
    screenshot: 'off',
    launchOptions: {
      args: [
        '--use-fake-ui-for-media-stream',
        '--use-fake-device-for-media-stream',
      ],
    },
  },
  projects: [
    {
      name: 'fixture_e2e',
      testMatch: /fixture\.spec\.ts/,
      use: {
        ...devices['Desktop Chrome'],
        baseURL: `http://127.0.0.1:${fixturePort}`,
      },
    },
    {
      name: 'live_backend_e2e',
      testMatch: /live-smoke\.spec\.ts/,
      use: {
        ...devices['Desktop Chrome'],
        baseURL: `http://127.0.0.1:${liveSmokePort}`,
      },
    },
  ],
  webServer: [
    {
      command: `"${process.execPath}" ./node_modules/next/dist/bin/next dev -p ${fixturePort}`,
      url: `http://127.0.0.1:${fixturePort}`,
      reuseExistingServer: true,
      timeout: 90_000,
      env: {
        NEXT_DIST_DIR: '.next-pw-fixture',
        NEXT_PUBLIC_API_MODE: 'fixture',
      },
    },
    {
      command: `"${process.execPath}" ./node_modules/next/dist/bin/next dev -p ${liveSmokePort}`,
      url: `http://127.0.0.1:${liveSmokePort}`,
      reuseExistingServer: true,
      timeout: 90_000,
      env: {
        NEXT_DIST_DIR: '.next-pw-live',
        NEXT_PUBLIC_API_BASE_URL:
          process.env.PW_LIVE_API_URL || 'http://127.0.0.1:59997',
      },
    },
  ],
});
