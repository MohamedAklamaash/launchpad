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
process.env.ORGS_ENABLED = 'false';

const { sequelize } = await import('@/db/sequalize');
const { InvitedUser, UserOTP, RefreshToken } = await import('@/db');
const { InvitedUserAuthService } =
    await import('@/service/invited-users/invited-user.auth.service');
const { hashPassword } = await import('@/utils/handle-password');
const { HttpError } = await import('@launchpad/common');

const withTransactionMock = () =>
    mock.method(sequelize, 'transaction', async (cb: (t: object) => unknown) =>
        cb({ afterCommit: () => undefined }),
    );

const service = new InvitedUserAuthService();

test('credentials sign-in: a verified account can log in (UserOTP is never consulted)', async () => {
    const txSpy = withTransactionMock();
    const passwordHash = await hashPassword('secret123');
    const findUserSpy = mock.method(InvitedUser, 'findOne', async () => ({
        id: 'user-1',
        email: 'a@example.com',
        user_name: 'a',
        role: 'user',
        roles: {},
        infra_id: ['infra-1'],
        password_hash: passwordHash,
        created_at: new Date(),
        email_verified_at: new Date(),
    }));
    const findOtpSpy = mock.method(UserOTP, 'findOne', async () => {
        throw new Error('login() must never query UserOTP');
    });
    const refreshSpy = mock.method(
        RefreshToken,
        'create',
        async () => ({ token_id: 'tok-1' }) as unknown,
    );

    try {
        const result = await service.login({ email: 'a@example.com', password: 'secret123' });
        assert.ok(result.accessToken);
    } finally {
        txSpy.mock.restore();
        findUserSpy.mock.restore();
        findOtpSpy.mock.restore();
        refreshSpy.mock.restore();
    }
});

test('R1: a verified user invited to a second infra (is_authenticated reset to false) can still log in', async () => {
    const txSpy = withTransactionMock();
    const passwordHash = await hashPassword('secret123');
    const findUserSpy = mock.method(InvitedUser, 'findOne', async () => ({
        id: 'user-1',
        email: 'a@example.com',
        user_name: 'a',
        role: 'user',
        roles: {},
        infra_id: ['infra-1', 'infra-2'],
        password_hash: passwordHash,
        created_at: new Date(),
        is_authenticated: false,
        email_verified_at: new Date('2024-01-01T00:00:00Z'),
    }));
    const findOtpSpy = mock.method(UserOTP, 'findOne', async () => {
        throw new Error('login() must never query UserOTP');
    });
    const refreshSpy = mock.method(
        RefreshToken,
        'create',
        async () => ({ token_id: 'tok-1' }) as unknown,
    );

    try {
        const result = await service.login({ email: 'a@example.com', password: 'secret123' });
        assert.ok(result.accessToken);
    } finally {
        txSpy.mock.restore();
        findUserSpy.mock.restore();
        findOtpSpy.mock.restore();
        refreshSpy.mock.restore();
    }
});

test('H1(a): login is blocked for an unverified account even once its registration OTP has expired/is gone', async () => {
    const txSpy = withTransactionMock();
    const passwordHash = await hashPassword('secret123');
    const findUserSpy = mock.method(InvitedUser, 'findOne', async () => ({
        id: 'attacker-invited-row',
        email: 'victim@example.com',
        user_name: 'attacker-chosen-name',
        password_hash: passwordHash,
        is_authenticated: false,
    }));
    const findOtpSpy = mock.method(UserOTP, 'findOne', async () => null);
    const refreshSpy = mock.method(RefreshToken, 'create', async () => {
        throw new Error('must never mint a token for an unverified account');
    });

    try {
        await assert.rejects(
            () => service.login({ email: 'victim@example.com', password: 'secret123' }),
            (error: unknown) => error instanceof HttpError && error.statusCode === 401,
        );
    } finally {
        txSpy.mock.restore();
        findUserSpy.mock.restore();
        findOtpSpy.mock.restore();
        refreshSpy.mock.restore();
    }
});
