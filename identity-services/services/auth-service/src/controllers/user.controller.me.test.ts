import { test, mock } from 'node:test';
import assert from 'node:assert/strict';
import type { Request, Response } from 'express';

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
process.env.GITHUB_CLIENT_ID = 'test-client-id';
process.env.GITHUB_CLIENT_SECRET = 'test';
process.env.REDIS_HOST = '127.0.0.1';
process.env.REDIS_PORT = '1';
process.env.REDIS_PASSWORD = 'test';
process.env.RABBITMQ_URL = 'amqp://guest:guest@127.0.0.1:1/';

const { GetCurrentUser } = await import('@/controllers/user.controller');
const { User } = await import('@/db');
const { signAccessToken } = await import('@/utils/handle-token');

const GITHUB_SECRET = 'gho_super_secret_value';

const storedUser = {
    id: 'u1',
    email: 'octocat@example.com',
    user_name: 'octocat',
    role: 'super_admin',
    profile_url: 'https://example.com/a.png',
    infra_id: [],
    metadata: {
        github: {
            id: '12345',
            username: 'octocat',
            email: 'octocat@example.com',
            profile_url: 'https://example.com/a.png',
            token: GITHUB_SECRET,
        },
    },
    created_at: new Date(),
    updated_at: new Date(),
};

test('GET /me response never contains the GitHub OAuth token', async () => {
    const find = mock.method(User, 'findByPk', async () => storedUser as never);
    try {
        const token = signAccessToken({
            sub: 'u1',
            email: storedUser.email,
            user_name: 'octocat',
            role: 'super_admin',
            auth_time: Math.floor(Date.now() / 1000),
        });
        let status: number | undefined;
        let body: unknown;
        const res = {
            status(code: number) {
                status = code;
                return res;
            },
            json(payload: unknown) {
                body = payload;
                return res;
            },
        } as unknown as Response;

        await GetCurrentUser({ headers: { authorization: `Bearer ${token}` } } as Request, res);

        assert.equal(status, 200);
        assert.equal(JSON.stringify(body).includes(GITHUB_SECRET), false);
        const github = (body as { metadata: { github: Record<string, unknown> } }).metadata.github;
        assert.equal(github.username, 'octocat');
        assert.equal('token' in github, false);
        assert.equal(storedUser.metadata.github.token, GITHUB_SECRET);
    } finally {
        find.mock.restore();
    }
});
