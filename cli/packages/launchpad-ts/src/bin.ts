#!/usr/bin/env node
import { main } from './main';

const controller = new AbortController();
process.on('SIGINT', () => controller.abort());

const code = await main(process.argv.slice(2), {
    env: process.env,
    stdout: process.stdout,
    stderr: process.stderr,
    stdin: process.stdin,
    interactive: Boolean(process.stdin.isTTY && process.stdout.isTTY),
    signal: controller.signal,
});
process.exit(code);
