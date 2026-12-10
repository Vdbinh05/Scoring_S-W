import crypto from 'node:crypto';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { CONSUMED_CONTRACT_META } from '@/contracts/openapi-types.generated';

interface ExamplesLockManifest {
  contract_id: string;
  pinned_be_sha: string;
  files: Record<string, string>;
}

function resolveExamplesDir(): string {
  const candidates = [
    path.resolve(process.cwd(), 'tests', 'fixtures', 'sw-api-v1-examples'),
    path.resolve(
      process.cwd(),
      'apps',
      'web',
      'tests',
      'fixtures',
      'sw-api-v1-examples',
    ),
  ];
  for (const dir of candidates) {
    if (fs.existsSync(path.join(dir, 'examples.lock.json'))) {
      return dir;
    }
  }
  throw new Error(
    'Unable to locate versioned sw-api-v1 contract examples directory (tests/fixtures/sw-api-v1-examples)',
  );
}

/**
 * Loads a versioned canonical sw-api-v1 example JSON file without requiring BE Git objects
 * in shallow FE-only CI checkouts (INT-007), while verifying its pinned SHA-256 lock
 * and opportunistically cross-checking Git object parity when the BE commit is present locally.
 */
export function loadCanonicalContractExample(fileName: string): unknown {
  const dir = resolveExamplesDir();
  const lockRaw = fs.readFileSync(path.join(dir, 'examples.lock.json'), 'utf8');
  const lock = JSON.parse(lockRaw) as ExamplesLockManifest;

  if (lock.pinned_be_sha !== CONSUMED_CONTRACT_META.consumed_be_sha) {
    throw new Error(
      `Contract example lock SHA (${lock.pinned_be_sha}) does not match consumed-contract.json (${CONSUMED_CONTRACT_META.consumed_be_sha})`,
    );
  }

  const expectedSha = lock.files[fileName];
  if (!expectedSha) {
    throw new Error(
      `Contract example '${fileName}' is not registered in examples.lock.json`,
    );
  }

  const fullPath = path.join(dir, fileName);
  const bytes = fs.readFileSync(fullPath);
  const actualSha = crypto.createHash('sha256').update(bytes).digest('hex');
  if (actualSha !== expectedSha) {
    throw new Error(
      `SHA-256 mismatch on '${fileName}': expected ${expectedSha}, got ${actualSha}`,
    );
  }

  // Optional parity check when local Git repository also contains the pinned BE commit object
  try {
    const repoRoot = path.resolve(dir, '..', '..', '..', '..', '..');
    const gitBytes = execFileSync(
      'git',
      [
        'show',
        `${CONSUMED_CONTRACT_META.consumed_be_sha}:packages/contracts/examples/${fileName}`,
      ],
      { cwd: repoRoot, stdio: ['ignore', 'pipe', 'ignore'], maxBuffer: 2 * 1024 * 1024 },
    );
    const gitSha = crypto.createHash('sha256').update(gitBytes).digest('hex');
    if (gitSha !== actualSha) {
      throw new Error(
        `Versioned example '${fileName}' drifted from Git object ${CONSUMED_CONTRACT_META.consumed_be_sha}`,
      );
    }
  } catch (err) {
    if (err instanceof Error && err.message.includes('drifted from Git object')) {
      throw err;
    }
    // Missing BE Git object in FE-only shallow clone is expected and supported cleanly.
  }

  return JSON.parse(bytes.toString('utf8'));
}
