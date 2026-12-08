import { defineConfig, devices } from '@playwright/test';

const fixturePort = Number(process.env.PW_FIXTURE_PORT || 3120);
const stubPort = Number(
  process.env.PW_STUB_PORT || process.env.PW_LIVE_PORT || 3121,
);

const argvJoined = process.argv.join(' ');
const onlyFixtureProject =
  argvJoined.includes('fixture_e2e') &&
  !argvJoined.includes('http_stub_offline_e2e');
const onlyStubProject =
  argvJoined.includes('http_stub_offline_e2e') &&
  !argvJoined.includes('fixture_e2e');

const fixtureServer = {
  command: `"${process.execPath}" ./node_modules/next/dist/bin/next dev -H 127.0.0.1 -p ${fixturePort}`,
  url: `http://127.0.0.1:${fixturePort}`,
  reuseExistingServer: true,
  timeout: 90_000,
  env: {
    NEXT_DIST_DIR: '.next-pw-fixture',
    NEXT_PUBLIC_API_MODE: 'fixture',
  },
};

const stubServer = {
  command: `"${process.execPath}" ./node_modules/next/dist/bin/next dev -H 127.0.0.1 -p ${stubPort}`,
  url: `http://127.0.0.1:${stubPort}`,
  reuseExistingServer: true,
  timeout: 90_000,
  env: {
    NEXT_DIST_DIR: '.next-pw-http-stub',
    NEXT_PUBLIC_API_BASE_URL:
      process.env.PW_STUB_API_URL ||
      process.env.PW_LIVE_API_URL ||
      'http://127.0.0.1:59997',
  },
};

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
      name: 'http_stub_offline_e2e',
      testMatch: /(http-stub-offline|fe-11b-01-resume)\.spec\.ts/,
      use: {
        ...devices['Desktop Chrome'],
        baseURL: `http://127.0.0.1:${stubPort}`,
      },
    },
  ],
  webServer: onlyFixtureProject
    ? [fixtureServer]
    : onlyStubProject
      ? [stubServer]
      : [fixtureServer, stubServer],
});
