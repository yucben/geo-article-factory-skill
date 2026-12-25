#!/usr/bin/env node
/**
 * Cross-OS Python launcher for package.json npm scripts (Windows, macOS, Linux).
 * Resolves python3 / python / py -3 automatically and enables PYTHONUTF8=1.
 */
import { spawnSync } from 'node:child_process';

const args = process.argv.slice(2);
if (!args.length) {
  console.error('Usage: node scripts/run_py.mjs <python-args...>');
  process.exit(2);
}

const candidates =
  process.platform === 'win32'
    ? [
        ['python', []],
        ['py', ['-3']],
        ['python3', []],
      ]
    : [
        ['python3', []],
        ['python', []],
      ];

for (const [bin, prefix] of candidates) {
  const probe = spawnSync(
    bin,
    [...prefix, '-c', 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)'],
    { stdio: 'ignore', windowsHide: process.platform === 'win32' }
  );
  if (probe.status === 0) {
    const res = spawnSync(bin, [...prefix, ...args], {
      stdio: 'inherit',
      windowsHide: process.platform === 'win32',
      env: { ...process.env, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' },
    });
    process.exit(res.status ?? 1);
  }
}

console.error('Python 3.9+ not found on PATH (tried python3, python, py -3). Install from https://www.python.org/downloads/');
process.exit(1);
