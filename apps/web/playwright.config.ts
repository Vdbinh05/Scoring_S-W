import fs from 'node:fs';
import { randomUUID } from 'node:crypto';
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

function resolveChromiumExecutable(): string | undefined {
  if (process.env.PW_CHROMIUM_EXECUTABLE) {
    return process.env.PW_CHROMIUM_EXECUTABLE;
  }
  const pwDir = process.env.PLAYWRIGHT_BROWSERS_PATH || '/tmp/pw_browsers';
  if (fs.existsSync(pwDir)) {
    const entries = fs
      .readdirSync(pwDir)
      .filter((e) => e.startsWith('chromium-'))
      .sort()
      .reverse();
    for (const entry of entries) {
      const candidate = `${pwDir}/${entry}/chrome-linux64/chrome`;
      if (fs.existsSync(candidate)) {
        return candidate;
      }
    }
  }
  return undefined;
}

const resolvedChromium = resolveChromiumExecutable();
function testServer(kind: 'FIXTURE' | 'STUB', port: number) {
  const fixture = kind === 'FIXTURE';
  const explicitDir = process.env[`PW_${kind}_DIST_DIR`];
  const expectedBuild = process.env[`PW_${kind}_BUILD_ID`];
  if (Boolean(explicitDir) !== Boolean(expectedBuild)) {
    throw new Error(`Set both PW_${kind}_DIST_DIR and PW_${kind}_BUILD_ID for production E2E.`);
  }
  if (explicitDir && !/^\.next-[A-Za-z0-9-]+$/.test(explicitDir)) {
    throw new Error('Use a dedicated .next-* build directory for E2E.');
  }
  if (explicitDir) {
    const actualBuild = fs.readFileSync(`${explicitDir}/BUILD_ID`, 'utf8').trim();
    if (actualBuild !== expectedBuild) throw new Error(`Unexpected ${kind} E2E build ID.`);
    console.log(`[${kind} E2E] BUILD_ID=${actualBuild}`);
  }
  return {
    command: `"${process.execPath}" ./node_modules/next/dist/bin/next ${explicitDir ? 'start' : 'dev'} -H 127.0.0.1 -p ${port}`,
    url: `http://127.0.0.1:${port}`,
    reuseExistingServer: false,
    timeout: 120_000,
    env: {
      NEXT_DIST_DIR: explicitDir ?? `.next-pw-${kind.toLowerCase()}-${randomUUID()}`,
      NEXT_PUBLIC_API_MODE: fixture ? 'fixture' : 'live',
      NEXT_PUBLIC_API_VERSION: 'v2',
      NEXT_PUBLIC_API_PROFILE: 'custom-practice-v1',
      NEXT_PUBLIC_ENABLE_FIXTURE_E2E: fixture ? '1' : '0',
      NEXT_PUBLIC_API_BASE_URL: '',
      SW_API_UPSTREAM_ORIGIN: '',
    },
  };
}

const fixtureServer = onlyStubProject ? undefined : testServer('FIXTURE', fixturePort);
const stubServer = onlyFixtureProject ? undefined : testServer('STUB', stubPort);

export default defineConfig({
  testDir: './tests/e2e',
  fullyParallel: false,
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  workers: 1,
  reporter: 'list',
  timeout: 60_000,
  use: {
    trace: 'off',
    screenshot: 'off',
    launchOptions: {
      ...(resolvedChromium ? { executablePath: resolvedChromium } : {}),
      args: [
        '--no-sandbox',
        '--disable-setuid-sandbox',
        '--disable-dev-shm-usage',
        '--use-fake-ui-for-media-stream',
        '--use-fake-device-for-media-stream',
      ],
    },
  },
  projects: [
    {
      name: 'fixture_e2e',
      testMatch: /fixture.*\.spec\.ts/,
      use: {
        ...devices['Desktop Chrome'],
        baseURL: `http://127.0.0.1:${fixturePort}`,
      },
    },
    {
      name: 'http_stub_offline_e2e',
      // http-stub-offline.spec.ts is the retained previous UI suite for the cd00713 baseline.
      testMatch: /(fe-11b-01-resume|v3-v2-contract-stub|fe24f-v2-auth)\.spec\.ts/,
      use: {
        ...devices['Desktop Chrome'],
        baseURL: `http://127.0.0.1:${stubPort}`,
      },
    },
  ],
  webServer: [fixtureServer, stubServer].filter((server) => server !== undefined),
});
