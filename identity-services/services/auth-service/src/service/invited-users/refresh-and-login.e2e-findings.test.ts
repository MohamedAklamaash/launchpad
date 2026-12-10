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
process.env.JWT_REFRESH_EXPIRES_IN = '30d';
process.env.GATEWAY_URL = 'http://localhost:8000';
process.env.GITHUB_TOKEN = 'ghp_test';
process.env.GITHUB_CLIENT_ID = 'test';
process.env.GITHUB_CLIENT_SECRET = 'test';
process.env.REDIS_HOST = '127.0.0.1';
process.env.REDIS_PORT = '1';
process.env.REDIS_PASSWORD = 'test';
process.env.RABBITMQ_URL = 'amqp://guest:guest@127.0.0.1:1/';
process.env.ORGS_ENABLED = 'true';

const { sequelize } = await import('@/db/sequalize');
const { InvitedUser, Membership, RefreshToken, User } = await import('@/db');
const { InvitedUserAuthService } =
    await import('@/service/invited-users/invited-user.auth.service');
const { signRefreshToken, verifyAccessToken, verifyRefreshToken } =
    await import('@/utils/handle-token');
const { personalOrgId } = await import('@/utils/org-id');
const { hashPassword } = await import('@/utils/handle-password');
const { HttpError } = await import('@launchpad/common');
const { loginFailures } = await import('@/utils/otp-attempts');

const service = new InvitedUserAuthService();
const GITHUB_USER_ID = '019f2c2b-9b19-71a9-8f3e-cd81d13e0001';
const ACCOUNT_ID = '9762168d-fbdc-5ee1-aa27-39ad30b60001';
const TEAM_ORG = '019f2c2b-9b19-71a9-8f3e-cd81d13e0abc';

const withTx = () =>
    mock.method(sequelize, 'transaction', async (cb: (t: object) => unknown) =>
        cb({ LOCK: { UPDATE: 'UPDATE' }, afterCommit: () => undefined }),
    );

const githubUser = {
    id: GITHUB_USER_ID,
    email: 'octocat@example.com',
    user_name: 'octocat',
    role: 'super_admin',
    infra_id: [],
    account_id: ACCOUNT_ID,
    profile_url: 'https://example.com/a.png',
    created_at: new Date('2026-01-01T00:00:00Z'),
};

test('B1: a GitHub user (users table) can refresh, keeping org, account and auth_time', async () => {
    const authTime = Math.floor(Date.now() / 1000) - 3600;
    const destroy = mock.fn(async () => undefined);
    let created: Record<string, unknown> = {};
    const spies = [
        withTx(),
        mock.method(RefreshToken, 'findOne', async () => ({ active_org_id: TEAM_ORG, destroy })),
        mock.method(InvitedUser, 'findByPk', async () => null),
        mock.method(User, 'findByPk', async () => githubUser),
        mock.method(Membership, 'findOne', async () => ({ id: 'm1' })),
        mock.method(RefreshToken, 'create', async (attrs: Record<string, unknown>) => {
            created = attrs;
            return { ...attrs, token_id: 'tok-2' };
        }),
    ];
    try {
        const result = await service.refresh(
            signRefreshToken({ sub: GITHUB_USER_ID, tokenId: 'tok-1', auth_time: authTime }),
        );
        const access = verifyAccessToken(result.accessToken);
        assert.equal(access.sub, GITHUB_USER_ID);
        assert.equal(access.org_id, TEAM_ORG);
        assert.equal(access.account_id, ACCOUNT_ID);
        assert.equal(access.auth_time, authTime, 'refresh never resets auth_time');
        assert.equal(verifyRefreshToken(result.refreshToken).tokenId, 'tok-2');
        assert.equal(created.user_id, GITHUB_USER_ID);
        assert.equal(destroy.mock.callCount(), 1, 'the redeemed refresh token is single-use');
    } finally {
        spies.forEach((s) => s.mock.restore());
    }
});

test('B1: a GitHub user removed from the token org falls back to their personal org', async () => {
    const spies = [
        withTx(),
        mock.method(RefreshToken, 'findOne', async () => ({
            active_org_id: TEAM_ORG,
            destroy: async () => undefined,
        })),
        mock.method(InvitedUser, 'findByPk', async () => null),
        mock.method(User, 'findByPk', async () => githubUser),
        mock.method(Membership, 'findOne', async () => null),
        mock.method(RefreshToken, 'create', async (a: object) => ({ ...a, token_id: 'tok-3' })),
    ];
    try {
        const result = await service.refresh(
            signRefreshToken({ sub: GITHUB_USER_ID, tokenId: 'tok-1' }),
        );
        assert.equal(verifyAccessToken(result.accessToken).org_id, personalOrgId(GITHUB_USER_ID));
    } finally {
        spies.forEach((s) => s.mock.restore());
    }
});

test('B1: a refresh token whose user exists in neither table is a 401, not a 404', async () => {
    const spies = [
        withTx(),
        mock.method(RefreshToken, 'findOne', async () => ({
            active_org_id: null,
            destroy: async () => undefined,
        })),
        mock.method(InvitedUser, 'findByPk', async () => null),
        mock.method(User, 'findByPk', async () => null),
    ];
    try {
        await assert.rejects(
            service.refresh(signRefreshToken({ sub: GITHUB_USER_ID, tokenId: 'tok-1' })),
            (e: unknown) => e instanceof HttpError && e.statusCode === 401,
        );
    } finally {
        spies.forEach((s) => s.mock.restore());
    }
});

const loginFailure = async (row: unknown, password: string) => {
    const spies = [
        withTx(),
        mock.method(InvitedUser, 'findOne', async () => row),
        mock.method(loginFailures, 'blockedForSeconds', async () => 0),
        mock.method(loginFailures, 'record', async () => undefined),
    ];
    try {
        await service.login({ email: 'someone@example.com', password });
        assert.fail('login should have failed');
    } catch (e) {
        assert.ok(e instanceof HttpError);
        return { status: e.statusCode, message: e.message };
    } finally {
        spies.forEach((s) => s.mock.restore());
    }
};

test('B3: unknown email and wrong password get the identical answer', async () => {
    const hash = await hashPassword('the-right-password');
    const known = {
        password_hash: hash,
        email_verified_at: new Date(),
        password_reset_required_at: null,
    };
    const unknown = await loginFailure(null, 'whatever-password');
    const wrong = await loginFailure(known, 'not-the-password');
    assert.deepEqual(unknown, { status: 401, message: 'Wrong email or password' });
    assert.deepEqual(wrong, unknown);
});
