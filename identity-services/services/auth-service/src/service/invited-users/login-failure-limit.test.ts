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
const { InvitedUser } = await import('@/db');
const { InvitedUserAuthService } =
    await import('@/service/invited-users/invited-user.auth.service');
const { hashPassword } = await import('@/utils/handle-password');
const { HttpError } = await import('@launchpad/common');
const { loginFailures, MAX_LOGIN_FAILURES_PER_WINDOW } = await import('@/utils/otp-attempts');

const service = new InvitedUserAuthService();
const EMAIL = 'someone@example.com';

const withTx = () =>
    mock.method(sequelize, 'transaction', async (cb: (t: object) => unknown) =>
        cb({ LOCK: { UPDATE: 'UPDATE' }, afterCommit: () => undefined }),
    );

const inMemoryLimiter = () => {
    const counts = new Map<string, number>();
    return [
        mock.method(loginFailures, 'blockedForSeconds', async (email: string) =>
            (counts.get(email) ?? 0) >= MAX_LOGIN_FAILURES_PER_WINDOW ? 600 : 0,
        ),
        mock.method(loginFailures, 'record', async (email: string) => {
            counts.set(email, (counts.get(email) ?? 0) + 1);
        }),
        mock.method(loginFailures, 'clear', async (email: string) => {
            counts.delete(email);
        }),
    ];
};

const statusOf = async (attempt: Promise<unknown>) => {
    try {
        await attempt;
        return 200;
    } catch (e) {
        assert.ok(e instanceof HttpError);
        return e.statusCode;
    }
};

const knownUser = async () => ({
    id: '019f2c2b-9b19-71a9-8f3e-cd81d13e0001',
    email: EMAIL,
    password_hash: await hashPassword('the-right-password'),
    email_verified_at: new Date(),
    password_reset_required_at: null,
});

test('after the failure limit, the next attempt is 429 and skips the user lookup', async () => {
    const findOne = mock.fn(async () => null);
    const spies = [withTx(), mock.method(InvitedUser, 'findOne', findOne), ...inMemoryLimiter()];
    try {
        for (let i = 0; i < MAX_LOGIN_FAILURES_PER_WINDOW; i++) {
            assert.equal(await statusOf(service.login({ email: EMAIL, password: 'guess' })), 401);
        }
        const lookups = findOne.mock.callCount();
        try {
            await service.login({ email: EMAIL, password: 'guess' });
            assert.fail('expected 429');
        } catch (e) {
            assert.ok(e instanceof HttpError);
            assert.equal(e.statusCode, 429);
            assert.match(
                e.message,
                /Too many failed sign-ins for this email\. Try again in 10 minutes\./,
            );
            assert.deepEqual(e.details, { retry_after_seconds: 600 });
        }
        assert.equal(findOne.mock.callCount(), lookups);
    } finally {
        spies.forEach((s) => s.mock.restore());
    }
});

test('wrong passwords on a real account count the same as unknown emails', async () => {
    const user = await knownUser();
    const spies = [
        withTx(),
        mock.method(InvitedUser, 'findOne', async () => user),
        ...inMemoryLimiter(),
    ];
    try {
        for (let i = 0; i < MAX_LOGIN_FAILURES_PER_WINDOW; i++) {
            assert.equal(await statusOf(service.login({ email: EMAIL, password: 'guess' })), 401);
        }
        assert.equal(
            await statusOf(service.login({ email: EMAIL, password: 'the-right-password' })),
            429,
        );
    } finally {
        spies.forEach((s) => s.mock.restore());
    }
});

test('a correct password clears the failure count', async () => {
    const user = await knownUser();
    const spies = [
        withTx(),
        mock.method(InvitedUser, 'findOne', async () => user),
        ...inMemoryLimiter(),
    ];
    const createRefresh = mock.method(
        InvitedUserAuthService.prototype as unknown as Record<string, () => Promise<unknown>>,
        'createRefreshToken',
        async () => ({ token_id: 't', active_org_id: null }),
    );
    const buildAuth = mock.method(
        InvitedUserAuthService.prototype as unknown as Record<string, () => unknown>,
        'buildAuthResponse',
        () => ({ access_token: 'a' }),
    );
    try {
        for (let i = 0; i < MAX_LOGIN_FAILURES_PER_WINDOW - 1; i++) {
            await statusOf(service.login({ email: EMAIL, password: 'guess' }));
        }
        assert.equal(
            await statusOf(service.login({ email: EMAIL, password: 'the-right-password' })),
            200,
        );
        assert.equal(await statusOf(service.login({ email: EMAIL, password: 'guess' })), 401);
        assert.equal(await statusOf(service.login({ email: EMAIL, password: 'guess' })), 401);
    } finally {
        [...spies, createRefresh, buildAuth].forEach((s) => s.mock.restore());
    }
});

test('an unavailable limiter does not block sign-in', async () => {
    const user = await knownUser();
    const down = async () => {
        throw new Error('redis down');
    };
    const spies = [
        withTx(),
        mock.method(InvitedUser, 'findOne', async () => user),
        mock.method(loginFailures, 'blockedForSeconds', down),
        mock.method(loginFailures, 'record', down),
        mock.method(loginFailures, 'clear', down),
        mock.method(console, 'error', () => undefined),
    ];
    try {
        assert.equal(await statusOf(service.login({ email: EMAIL, password: 'guess' })), 401);
    } finally {
        spies.forEach((s) => s.mock.restore());
    }
});
