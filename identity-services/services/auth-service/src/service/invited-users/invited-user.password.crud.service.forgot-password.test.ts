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

const { sequelize } = await import('@/db/sequalize');
const { AuthIdentity, InvitedUser, User, UserOTP } = await import('@/db');
const { PasswordService } =
    await import('@/service/invited-users/invited-user.password.crud.service');
const { userAuthenticationQueue } = await import('@/messaging/producer/user-created.message');
const { otpAttempts } = await import('@/utils/otp-attempts');

const withTransactionMock = () =>
    mock.method(sequelize, 'transaction', async (cb: (t: object) => unknown) =>
        cb({ afterCommit: () => undefined }),
    );

// Every test below is exercising something past the throttle gate, so it's stubbed open
// by default; the two throttle-specific tests override it.
const withThrottleAllowed = () =>
    mock.method(otpAttempts, 'shouldThrottleForgotPassword', async () => false);

const withoutGithubAccount = () => mock.method(User, 'findOne', async () => null);

const passwordService = new PasswordService();

test('requestPasswordReset resolves (never throws) for an unknown email, and queues nothing', async () => {
    const throttleSpy = withThrottleAllowed();
    const txSpy = withTransactionMock();
    const githubSpy = withoutGithubAccount();
    const findUserSpy = mock.method(InvitedUser, 'findOne', async () => null);
    const queueSpy = mock.method(userAuthenticationQueue, 'add', async () => undefined as never);

    try {
        const result = await passwordService.requestPasswordReset({ email: 'ghost@example.com' });
        assert.equal(result, undefined);
        assert.equal(queueSpy.mock.callCount(), 0);
    } finally {
        throttleSpy.mock.restore();
        txSpy.mock.restore();
        findUserSpy.mock.restore();
        githubSpy.mock.restore();
        queueSpy.mock.restore();
    }
});

test('requestPasswordReset resolves (never throws) for an account with no infra', async () => {
    const throttleSpy = withThrottleAllowed();
    const txSpy = withTransactionMock();
    const findUserSpy = mock.method(InvitedUser, 'findOne', async () => ({
        id: 'user-1',
        email: 'no-infra@example.com',
        infra_id: [],
        user_name: 'no-infra',
    }));
    const queueSpy = mock.method(userAuthenticationQueue, 'add', async () => undefined as never);

    try {
        const result = await passwordService.requestPasswordReset({
            email: 'no-infra@example.com',
        });
        assert.equal(result, undefined);
        assert.equal(queueSpy.mock.callCount(), 0);
    } finally {
        throttleSpy.mock.restore();
        txSpy.mock.restore();
        findUserSpy.mock.restore();
        queueSpy.mock.restore();
    }
});

test('requestPasswordReset never returns the OTP for a known email — the queued email is the only channel', async () => {
    const throttleSpy = withThrottleAllowed();
    const txSpy = withTransactionMock();
    const findUserSpy = mock.method(InvitedUser, 'findOne', async () => ({
        id: 'user-1',
        email: 'known@example.com',
        infra_id: ['infra-1'],
        user_name: 'known',
    }));
    const destroyOtpSpy = mock.method(UserOTP, 'destroy', async () => 0);
    const createOtpSpy = mock.method(UserOTP, 'create', async () => ({ otp: '123456' }));
    let queuedOtp: string | undefined;
    const queueSpy = mock.method(
        userAuthenticationQueue,
        'add',
        async (_name: string, data: { otp: string }) => {
            queuedOtp = data.otp;
            return undefined as never;
        },
    );

    try {
        const result = await passwordService.requestPasswordReset({ email: 'known@example.com' });
        assert.equal(result, undefined);
        assert.equal(queueSpy.mock.callCount(), 1);
        // The OTP exists (it was queued for email delivery) but the method's return
        // value — what the HTTP layer could ever see — never carries it.
        assert.equal(typeof queuedOtp, 'string');

        // B3: createOTP must dedupe by purpose before minting the new code.
        assert.equal(destroyOtpSpy.mock.callCount(), 1);
        const destroyArgs = destroyOtpSpy.mock.calls[0]?.arguments[0] as { where: unknown };
        assert.deepEqual(destroyArgs.where, {
            invited_user_id: 'user-1',
            purpose: 'password-reset',
        });
        const createArgs = createOtpSpy.mock.calls[0]?.arguments[0] as { purpose: string };
        assert.equal(createArgs.purpose, 'password-reset');
    } finally {
        throttleSpy.mock.restore();
        txSpy.mock.restore();
        findUserSpy.mock.restore();
        destroyOtpSpy.mock.restore();
        createOtpSpy.mock.restore();
        queueSpy.mock.restore();
    }
});

test('requestPasswordReset fails open (proceeds) if the throttle check itself errors — a Redis outage must not silently disable password reset', async () => {
    const throttleSpy = mock.method(otpAttempts, 'shouldThrottleForgotPassword', async () => {
        throw new Error('redis unreachable');
    });
    const txSpy = withTransactionMock();
    const githubSpy = withoutGithubAccount();
    const findUserSpy = mock.method(InvitedUser, 'findOne', async () => null);
    const originalConsoleError = console.error;
    console.error = () => {};

    try {
        // Must resolve, not reject — a downstream Redis outage would otherwise take
        // down every password-reset request, not just throttled ones.
        await passwordService.requestPasswordReset({ email: 'a@example.com' });
    } finally {
        console.error = originalConsoleError;
        throttleSpy.mock.restore();
        txSpy.mock.restore();
        findUserSpy.mock.restore();
        githubSpy.mock.restore();
    }
});

test('requestPasswordReset is a silent no-op once the per-email throttle trips — no DB or queue work at all', async () => {
    const throttleSpy = mock.method(otpAttempts, 'shouldThrottleForgotPassword', async () => true);
    const txSpy = mock.method(sequelize, 'transaction', async () => {
        throw new Error('must not open a transaction once throttled');
    });
    const queueSpy = mock.method(userAuthenticationQueue, 'add', async () => undefined as never);

    try {
        const result = await passwordService.requestPasswordReset({
            email: 'spammed@example.com',
        });
        assert.equal(result, undefined);
        assert.equal(queueSpy.mock.callCount(), 0);
    } finally {
        throttleSpy.mock.restore();
        txSpy.mock.restore();
        queueSpy.mock.restore();
    }
});

test('requestPasswordReset looks the user up by lower-cased email, so a differently cased address still matches', async () => {
    const throttleSpy = withThrottleAllowed();
    const txSpy = withTransactionMock();
    let seenWhere: unknown;
    const githubSpy = withoutGithubAccount();
    const findUserSpy = mock.method(InvitedUser, 'findOne', async (opts: { where: unknown }) => {
        seenWhere = opts.where;
        return null;
    });

    try {
        await passwordService.requestPasswordReset({ email: ' Ghost@Example.COM ' });
        const { Where } = await import('sequelize/lib/utils');
        assert.ok(seenWhere instanceof Where);
        assert.equal((seenWhere as { logic: unknown }).logic, 'ghost@example.com');
    } finally {
        throttleSpy.mock.restore();
        txSpy.mock.restore();
        findUserSpy.mock.restore();
        githubSpy.mock.restore();
    }
});

test('requestPasswordReset tells a GitHub-only account by email that it has no password, with no code', async () => {
    const throttleSpy = withThrottleAllowed();
    const txSpy = withTransactionMock();
    const findUserSpy = mock.method(InvitedUser, 'findOne', async () => null);
    const githubSpy = mock.method(User, 'findOne', async () => ({
        id: 'gh-1',
        email: 'octo@example.com',
        user_name: 'octo',
        metadata: { github: { id: '1' } },
    }));
    const identitySpy = mock.method(AuthIdentity, 'findOne', async () => null);
    const queued: Record<string, unknown>[] = [];
    const queueSpy = mock.method(
        userAuthenticationQueue,
        'add',
        async (_name: string, data: Record<string, unknown>) => {
            queued.push(data);
            return undefined as never;
        },
    );

    try {
        await passwordService.requestPasswordReset({ email: 'Octo@Example.com' });
        assert.equal(queued.length, 1);
        assert.equal(queued[0]?.github_only, true);
        assert.equal(queued[0]?.email, 'octo@example.com');
        assert.deepEqual(queued[0]?.providers, ['GitHub']);
        assert.equal('otp' in queued[0]!, false);
    } finally {
        identitySpy.mock.restore();
        throttleSpy.mock.restore();
        txSpy.mock.restore();
        findUserSpy.mock.restore();
        githubSpy.mock.restore();
        queueSpy.mock.restore();
    }
});
