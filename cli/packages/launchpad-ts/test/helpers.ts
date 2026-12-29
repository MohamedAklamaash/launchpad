import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { PassThrough } from 'node:stream';
import { TOKEN } from 'fake-api';
import { main } from '../src/main';

export interface RunResult {
    code: number;
    stdout: string;
    stderr: string;
}

export interface RunOptions {
    env?: Record<string, string>;
    stdin?: string;
    interactive?: boolean;
    signal?: AbortSignal;
}

export async function tempConfigHome(): Promise<{ dir: string; cleanup: () => Promise<void> }> {
    const dir = await mkdtemp(path.join(tmpdir(), 'lp-cli-'));
    return { dir, cleanup: () => rm(dir, { recursive: true, force: true }) };
}

export async function run(argv: string[], opts: RunOptions = {}): Promise<RunResult> {
    let stdout = '';
    let stderr = '';
    const stdin = new PassThrough();
    stdin.end(opts.stdin ?? '');
    const code = await main(argv, {
        env: { LAUNCHPAD_RETRY_DELAY_MS: '1', ...opts.env },
        stdout: { write: (t: string) => ((stdout += t), true) },
        stderr: { write: (t: string) => ((stderr += t), true) },
        stdin,
        interactive: opts.interactive ?? false,
        signal: opts.signal,
    });
    assert.ok(!stdout.includes(TOKEN), 'token leaked to stdout');
    assert.ok(!stderr.includes(TOKEN), 'token leaked to stderr');
    return { code, stdout, stderr };
}
