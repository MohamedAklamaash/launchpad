import { test } from 'node:test';
import assert from 'node:assert/strict';

// env.ts validates process.env at import time via zod — every required field needs a
// value before the first (dynamic) import of anything that pulls it in, since these are
// test-only dummy values, never real secrets.
process.env.NODE_ENV = 'test';
process.env.INTERNAL_API_TOKEN = 'x'.repeat(32);
process.env.DATABASE_USER_NAME = 'test';
process.env.DATABASE_PASSWORD = 'test';
process.env.DATABASE_HOST = '127.0.0.1';
process.env.DATABASE_PORT = '1';
process.env.DATABASE_NAME = 'test';
process.env.AUTH_DB_URL = 'postgres://test:test@127.0.0.1:1/test';
process.env.JWT_SECRET = 'x'.repeat(32);
process.env.JWT_REFRESH_SECRET = 'y'.repeat(32);
process.env.JWT_EXPIRES_IN = '15m';
process.env.JWT_REFRESH_EXPIRES_IN = '7d';
process.env.GATEWAY_URL = 'http://localhost:8000';
process.env.GITHUB_TOKEN = 'ghp_test';
process.env.GITHUB_CLIENT_ID = 'test';
process.env.GITHUB_CLIENT_SECRET = 'test';
process.env.REDIS_HOST = '127.0.0.1';
process.env.REDIS_PORT = '1';
process.env.REDIS_PASSWORD = 'test';
process.env.RABBITMQ_URL = 'amqp://guest:guest@127.0.0.1:1/';

process.env.DEPLOY_ENV = 'production';

const { isPublicAddress, safeJson } = await import('@/utils/safe-fetch');

test('only globally routable addresses count as public', () => {
    for (const address of ['8.8.8.8', '1.1.1.1', '2606:4700:4700::1111']) {
        assert.equal(isPublicAddress(address), true, address);
    }
    for (const address of [
        '127.0.0.1',
        '10.1.2.3',
        '172.16.0.1',
        '192.168.1.1',
        '169.254.169.254',
        '100.64.0.1',
        '0.0.0.0',
        '::1',
        'fe80::1',
        'fd00::1',
        '::ffff:10.0.0.1',
        'not-an-ip',
    ]) {
        assert.equal(isPublicAddress(address), false, address);
    }
});

test('in production plain http, credentials in the URL and loopback hosts are refused before any request', async () => {
    await assert.rejects(safeJson({ method: 'GET', url: 'http://gitlab.example.com/api/v4/user' }));
    await assert.rejects(safeJson({ method: 'GET', url: 'https://user:pw@gitlab.example.com/' }));
    await assert.rejects(
        safeJson({ method: 'GET', url: 'https://localhost:1/api/v4/user', timeoutMs: 2000 }),
        /private or reserved/,
    );
    await assert.rejects(
        safeJson({ method: 'GET', url: 'https://127.0.0.1:1/api/v4/user', timeoutMs: 2000 }),
        /private or reserved/,
    );
});
