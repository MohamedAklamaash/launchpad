import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, it } from 'node:test';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js';
import { startFakeApi, TOKEN } from 'fake-api';

const pkgDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const bin = path.join(pkgDir, 'src', 'bin.ts');
const nodeArgs = ['--import', 'tsx', bin];

describe('stdio server', () => {
    it('completes the MCP handshake, lists tools and calls one against the API', async () => {
        const api = await startFakeApi();
        const transport = new StdioClientTransport({
            command: process.execPath,
            args: nodeArgs,
            cwd: pkgDir,
            env: {
                PATH: process.env.PATH ?? '',
                LAUNCHPAD_TOKEN: TOKEN,
                LAUNCHPAD_API_URL: api.url,
            },
            stderr: 'pipe',
        });
        const client = new Client({ name: 'stdio-test', version: '0' });
        try {
            await client.connect(transport);
            const { tools } = await client.listTools();
            assert.equal(tools.length, 11);
            const res = (await client.callTool({
                name: 'list_infrastructures',
                arguments: {},
            })) as {
                content: { text: string }[];
            };
            assert.match(res.content[0]?.text ?? '', /"name": "prod"/);
            assert.equal(api.requests[0]?.authorization, `Bearer ${TOKEN}`);
        } finally {
            await client.close();
            await api.close();
        }
    });

    it('refuses to start without a token', () => {
        const r = spawnSync(process.execPath, nodeArgs, {
            cwd: pkgDir,
            env: { PATH: process.env.PATH ?? '' },
            encoding: 'utf8',
        });
        assert.equal(r.status, 1);
        assert.match(r.stderr, /LAUNCHPAD_TOKEN is not set/);
    });

    it('--help and --version do not start the server or need a token', () => {
        for (const flag of ['--help', '--version']) {
            const r = spawnSync(process.execPath, [...nodeArgs, flag], {
                cwd: pkgDir,
                env: { PATH: process.env.PATH ?? '' },
                encoding: 'utf8',
            });
            assert.equal(r.status, 0, r.stderr);
            assert.ok(r.stdout.length > 0);
        }
    });
});
