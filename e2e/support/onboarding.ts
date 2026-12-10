import { execFile } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

// A valid, unique account/project/subscription id shaped like the form's own placeholder:
// every digit is randomised, everything else is kept, so it matches whatever the provider's pattern is.
export function idLike(placeholder: string): string {
  return placeholder.replace(/\d/g, () => String(Math.floor(Math.random() * 10)));
}

// Runs the onboarding command exactly as a customer would paste it. Only demo infrastructures
// (LAUNCHPAD_MOCK=1 in the command) are allowed: the script then makes no cloud calls.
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
