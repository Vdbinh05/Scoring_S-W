#!/usr/bin/env node
/**
 * Static & Anti-Slop linter + TypeScript compiler check for apps/web.
 * Verifies:
 * 1. tsc --noEmit passes cleanly.
 * 2. Zero Next.js fake scoring API routes under src/app/api or pages/api.
 * 3. Zero dangerous HTML sinks (dangerouslySetInnerHTML, innerHTML, outerHTML, document.write).
 * 4. Zero banned font families (Inter, Instrument Serif, Geist, monospace, Consolas, Courier New, ui-monospace) in src/.
 * 5. Zero em-dashes (\u2014) in authored UI source files under src/.
 * 6. Zero redundant role="dialog" or aria-modal on native <dialog>.
 */
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const webDir = path.resolve(__dirname, '..');
const srcDir = path.join(webDir, 'src');

// 1. Run TypeScript check
execFileSync(
  process.execPath,
  [path.join(webDir, 'node_modules', 'typescript', 'bin', 'tsc'), '--noEmit'],
  { cwd: webDir, stdio: 'inherit' },
);

// 2. Forbid Next.js backend/scoring API routes
const forbiddenRouteDirs = [
  path.join(srcDir, 'app', 'api'),
  path.join(webDir, 'app', 'api'),
  path.join(webDir, 'pages', 'api'),
];
for (const d of forbiddenRouteDirs) {
  if (fs.existsSync(d)) {
    console.error(`FAIL: Forbidden Next.js API directory exists: ${d}`);
    process.exit(1);
  }
}

function collectFiles(dir) {
  const results = [];
  if (!fs.existsSync(dir)) return results;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...collectFiles(full));
    } else if (/\.(ts|tsx|css|json)$/.test(entry.name)) {
      results.push(full);
    }
  }
  return results;
}

const bannedChecks = [
  { name: 'dangerouslySetInnerHTML', regex: /dangerouslySetInnerHTML/ },
  { name: 'innerHTML assignment', regex: /\.innerHTML\s*=/ },
  { name: 'document.write', regex: /document\.write\s*\(/ },
  {
    name: 'Banned font family (Inter / Instrument Serif / Geist / monospace)',
    regex: /\b(Inter|Instrument\s+Serif|Geist|ui-monospace|Consolas|Courier\s+New|monospace)\b/i,
  },
  {
    name: 'Forbidden em-dash (U+2014) in UI source',
    regex: /\u2014/,
  },
  {
    name: 'Redundant role="dialog" or aria-modal on native dialog',
    regex: /\b(role\s*=\s*["']dialog["']|aria-modal\s*=)/,
  },
];

let failures = 0;
for (const file of collectFiles(srcDir)) {
  const rel = path.relative(webDir, file);
  const content = fs.readFileSync(file, 'utf8');
  for (const check of bannedChecks) {
    if (check.regex.test(content)) {
      console.error(`FAIL [${check.name}] in ${rel}`);
      failures += 1;
    }
  }
}

if (failures > 0) {
  process.exit(1);
}

console.log('PASS: tsc --noEmit and static Anti-Slop + security checks clean.');
