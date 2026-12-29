import type { Readable } from 'node:stream';

export interface Io {
    env: NodeJS.ProcessEnv;
    stdout: { write(text: string): unknown };
    stderr: { write(text: string): unknown };
    stdin: Readable & { isTTY?: boolean; setRawMode?: (mode: boolean) => unknown };
    interactive: boolean;
    fetchImpl?: typeof fetch;
    signal?: AbortSignal;
}

export function sleep(ms: number, signal?: AbortSignal): Promise<void> {
    return new Promise((resolve) => {
        if (signal?.aborted) return resolve();
        const timer = setTimeout(done, ms);
        function done() {
            clearTimeout(timer);
            signal?.removeEventListener('abort', done);
            resolve();
        }
        signal?.addEventListener('abort', done, { once: true });
    });
}

async function readAll(stream: Readable): Promise<string> {
    const chunks: Buffer[] = [];
    for await (const chunk of stream) chunks.push(Buffer.from(chunk as Buffer));
    return Buffer.concat(chunks).toString('utf8');
}

function readHidden(io: Io): Promise<string> {
    return new Promise((resolve, reject) => {
        const stdin = io.stdin;
        let value = '';
        const finish = (err?: Error) => {
            stdin.setRawMode?.(false);
            stdin.removeListener('data', onData);
            stdin.pause();
            io.stderr.write('\n');
            if (err) reject(err);
            else resolve(value);
        };
        const onData = (chunk: Buffer) => {
            for (const ch of chunk.toString('utf8')) {
                if (ch === '\r' || ch === '\n') return finish();
                if (ch === '\u0003') return finish(new Error('Cancelled'));
                if (ch === '\u007f' || ch === '\b') value = value.slice(0, -1);
                else value += ch;
            }
        };
        stdin.setRawMode?.(true);
        stdin.resume();
        stdin.on('data', onData);
    });
}

export async function readSecret(io: Io, prompt: string): Promise<string> {
    if (io.stdin.isTTY) {
        io.stderr.write(prompt);
        return (await readHidden(io)).trim();
    }
    const text = await readAll(io.stdin);
    return (text.split(/\r?\n/)[0] ?? '').trim();
}

export async function confirm(io: Io, question: string): Promise<boolean> {
    io.stderr.write(`${question} [y/N] `);
    const answer = await new Promise<string>((resolve) => {
        io.stdin.once('data', (chunk: Buffer) => resolve(chunk.toString('utf8')));
        io.stdin.resume();
    });
    io.stdin.pause();
    return /^\s*y(es)?\s*$/i.test(answer);
}
