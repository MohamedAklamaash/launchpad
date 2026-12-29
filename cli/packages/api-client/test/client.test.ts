import assert from 'node:assert/strict';
import { mkdtemp, rm, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { describe, it } from 'node:test';
import {
    configDir,
    LaunchpadClient,
    maskToken,
    normalizeApiUrl,
    readConfig,
    redact,
    UsageError,
    writeConfig,
} from '../src';
import { startFakeApi, TOKEN } from 'fake-api';

describe('api url safety', () => {
    it('allows https and local http only', () => {
        assert.equal(normalizeApiUrl('https://x.example/'), 'https://x.example');
        assert.equal(normalizeApiUrl('http://localhost:3000'), 'http://localhost:3000');
        assert.equal(normalizeApiUrl('http://127.0.0.1:9'), 'http://127.0.0.1:9');
        assert.throws(() => normalizeApiUrl('http://x.example'), UsageError);
        assert.equal(normalizeApiUrl('http://x.example', true), 'http://x.example');
        assert.throws(() => normalizeApiUrl('ftp://x.example'), UsageError);
        assert.throws(() => normalizeApiUrl('nonsense'), UsageError);
    });
});

describe('redaction', () => {
    it('masks tokens in free text', () => {
        assert.equal(redact(`bad ${TOKEN} here`), 'bad lpt_*** here');
        assert.equal(
            redact('abcdefgh1234 and abcdefgh1234', 'abcdefgh1234'),
            'lpt_*** and lpt_***',
        );
        assert.equal(maskToken(TOKEN), 'lpt_***');
    });
});

describe('config', () => {
    it('picks the platform directory and writes 0600 files in a 0700 dir', async () => {
        assert.equal(
            configDir({ XDG_CONFIG_HOME: '/x' }, 'linux', '/h'),
            path.join('/x', 'launchpad'),
        );
        assert.equal(configDir({}, 'darwin', '/h'), path.join('/h', '.config', 'launchpad'));
        assert.equal(
            configDir({ APPDATA: 'C:\\A' }, 'win32', '/h'),
            path.join('C:\\A', 'launchpad'),
        );
        const dir = await mkdtemp(path.join(tmpdir(), 'lp-cfg-'));
        try {
            const file = path.join(dir, 'launchpad', 'config.json');
            await writeConfig(file, { token: TOKEN });
            await writeConfig(file, { token: TOKEN, apiUrl: 'https://a.example' });
            assert.equal((await stat(file)).mode & 0o777, 0o600);
            assert.equal((await stat(path.dirname(file))).mode & 0o777, 0o700);
            assert.equal((await readConfig(file)).apiUrl, 'https://a.example');
            assert.deepEqual(await readConfig(path.join(dir, 'missing.json')), {});
        } finally {
            await rm(dir, { recursive: true, force: true });
        }
    });
});

describe('client', () => {
    it('does not follow redirects with the token', async () => {
        const api = await startFakeApi();
        api.state.force = () => ({ status: 307, headers: { location: 'http://evil.example/' } });
        try {
            const client = new LaunchpadClient({ apiUrl: api.url, token: TOKEN });
            await assert.rejects(client.self(), /redirect/);
            assert.equal(api.requests.length, 1);
        } finally {
            await api.close();
        }
    });

    it('parses both error body shapes', async () => {
        const api = await startFakeApi();
        try {
            const client = new LaunchpadClient({ apiUrl: api.url, token: TOKEN });
            api.state.force = () => ({ status: 400, body: { error: 'drf style' } });
            await assert.rejects(client.self(), /drf style/);
            api.state.force = () => ({
                status: 400,
                body: { message: 'middleware style', code: 'x' },
            });
            await assert.rejects(client.self(), /middleware style/);
        } finally {
            await api.close();
        }
    });
});
