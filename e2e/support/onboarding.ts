import { execFile } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

export function idLike(placeholder: string): string {
  const digit = () => String(Math.floor(Math.random() * 10));
  if (/\d/.test(placeholder)) return placeholder.replace(/\d/g, digit);
  return `${placeholder}-${digit()}${digit()}${digit()}${digit()}`;
}

export function runOnboardingCommand(command: string): Promise<string> {
  if (!/LAUNCHPAD_MOCK=1/.test(command)) {
    throw new Error('the onboarding command is not a demo (mock) command; the suite only onboards demo infrastructures');
  }
  const cwd = mkdtempSync(join(tmpdir(), 'lp-onboard-'));
  return new Promise((resolve, reject) => {
    execFile('bash', ['-c', command], { cwd, timeout: 120_000 }, (err, stdout, stderr) => {
      rmSync(cwd, { recursive: true, force: true });
      if (err) reject(new Error(`onboarding command failed: ${err.message}\n${stdout}\n${stderr}`));
      else resolve(stdout);
    });
  });
}
