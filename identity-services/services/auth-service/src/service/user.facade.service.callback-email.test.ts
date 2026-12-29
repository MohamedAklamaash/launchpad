import { test, mock } from 'node:test';
import assert from 'node:assert/strict';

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
process.env.ORGS_ENABLED = 'true';

const { githubHttpClient } = await import('@/utils/http-client');
const { UserFacadeService } = await import('@/service/user.facade.service');

const service = new UserFacadeService();

const callbackWith = async (profileEmail: string | null, emails: unknown) => {
    const post = mock.method(githubHttpClient, 'post', async () => ({
        data: { access_token: 'gh-token' },
    }));
    const get = mock.method(githubHttpClient, 'get', async (url: string) => {
        if (url.endsWith('/user/emails')) {
            if (emails instanceof Error) throw emails;
            return { data: emails };
        }
        return { data: { login: 'octocat', id: 7, avatar_url: 'a', email: profileEmail } };
    });
    try {
        return await service.handleCallback({ code: 'c' });
    } finally {
        post.mock.restore();
        get.mock.restore();
    }
};

test('handleCallback uses the verified primary email even when the profile shows another', async () => {
    const result = await callbackWith('public@example.com', [
        { email: 'other@example.com', primary: false, verified: true, visibility: null },
        { email: 'primary@example.com', primary: true, verified: true, visibility: 'private' },
    ]);
    assert.equal(result.email, 'primary@example.com');
});

test('handleCallback does not trust a profile email GitHub does not list as verified', async () => {
    const result = await callbackWith('public@example.com', [
        { email: 'primary@example.com', primary: true, verified: false, visibility: null },
    ]);
    assert.equal(result.email, null);
});

test('handleCallback trusts the profile email when GitHub lists it as verified', async () => {
    const result = await callbackWith('public@example.com', [
        { email: 'public@example.com', primary: false, verified: true, visibility: 'public' },
        { email: 'primary@example.com', primary: true, verified: false, visibility: null },
    ]);
    assert.equal(result.email, 'public@example.com');
});

test('handleCallback does not trust the profile email when the verified-emails call fails', async () => {
    const result = await callbackWith('public@example.com', new Error('403'));
    assert.equal(result.email, null);
});

test('handleCallback survives the emails endpoint failing', async () => {
    const result = await callbackWith(null, new Error('403'));
    assert.equal(result.email, null);
});
