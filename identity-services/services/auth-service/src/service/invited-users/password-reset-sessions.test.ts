import { test, mock } from 'node:test';
import assert from 'node:assert/strict';

// env.ts validates process.env at import time via zod — dummy values only, never real
// secrets, and must be set before the first (dynamic) import of anything that pulls it in.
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
const { InvitedUser, RefreshToken } = await import('@/db');
const { otpAttempts, loginFailures } = await import('@/utils/otp-attempts');
const { UserOTP } = await import('@/db');
const { PasswordService } =
    await import('@/service/invited-users/invited-user.password.crud.service');
const { verifyAccessToken } = await import('@/utils/handle-token');
const { hashPassword } = await import('@/utils/handle-password');

const service = new PasswordService();

const stubTransaction = () =>
    mock.method(sequelize, 'transaction', async (cb: (t: object) => unknown) =>
        cb({ afterCommit: () => undefined }),
    );

const makeUser = async () => {
    const user = {
        id: 'user-1',
        email: 'a@example.test',
        password_hash: await hashPassword('old-password'),
        forgot_password: true,
        password_reset_required_at: null as Date | null,
        save: async () => user,
    };
    return user;
};

const issueResetToken = async (user: Awaited<ReturnType<typeof makeUser>>) => {
    mock.method(otpAttempts, 'claimAttempt', async () => ({
        userId: user.id,
        email: user.email,
        user_name: 'a',
        role: 'user',
        attempts: 1,
    }));
    mock.method(otpAttempts, 'resetAttempts', async () => undefined);
    mock.method(UserOTP, 'findOne', async () => ({ destroy: async () => undefined }));
    mock.method(InvitedUser, 'findByPk', async () => user);
    return service.verifyResetOTP({ email: user.email, otp: '123456' });
};

test('reset: revokes every refresh token, clears login lockout, and the token works once', async () => {
    stubTransaction();
    const user = await makeUser();
    const token = await issueResetToken(user);
    assert.equal(verifyAccessToken(token).scope, 'password_reset');

    const destroySpy = mock.method(RefreshToken, 'destroy', async () => 2);
    const clearSpy = mock.method(loginFailures, 'clear', async () => undefined);
    mock.method(
        (await import('@/db')).PasswordSettings,
        'upsert',
        async () => [undefined, true] as never,
    );

    assert.equal(
        await service.resetPassword({ reset_token: token, new_password: 'brand-new-1' }),
        true,
    );
    assert.equal(destroySpy.mock.calls.length, 1);
    assert.equal(
        (destroySpy.mock.calls[0].arguments[0] as { where: { user_id: string } }).where.user_id,
        'user-1',
    );
    assert.equal(clearSpy.mock.calls[0].arguments[0], user.email);

    await assert.rejects(
        service.resetPassword({ reset_token: token, new_password: 'another-pass-2' }),
        (error: { statusCode?: number; status?: number }) =>
            (error.statusCode ?? error.status) === 401,
    );
    assert.equal(destroySpy.mock.calls.length, 1);
    mock.restoreAll();
});

test('change password: rejects a policy violation, then revokes old sessions and returns a fresh pair', async () => {
    stubTransaction();
    const user = {
        ...(await makeUser()),
        user_name: 'Jane Doe',
        role: 'user',
        infra_id: [],
    };
    mock.method(InvitedUser, 'findByPk', async () => user);
    mock.method(
        (await import('@/db')).PasswordSettings,
        'upsert',
        async () => [undefined, true] as never,
    );
    const destroySpy = mock.method(RefreshToken, 'destroy', async () => 3);
    mock.method(RefreshToken, 'create', async () => ({ token_id: 'fresh-token' }) as never);

    await assert.rejects(
        service.updatePassword({
            user_id: user.id,
            old_password: 'old-password',
            new_password: 'password123',
        }),
        /commonly used/,
    );
    assert.equal(destroySpy.mock.calls.length, 0);

    const session = await service.updatePassword({
        user_id: user.id,
        old_password: 'old-password',
        new_password: 'a-much-better-pass-42',
    });
    assert.equal(destroySpy.mock.calls.length, 1);
    assert.ok(session.access_token && session.refresh_token);

    await assert.rejects(
        service.updatePassword({
            user_id: user.id,
            old_password: 'wrong-old-password',
            new_password: 'another-good-pass-43',
        }),
        /Invalid current password/,
    );
    mock.restoreAll();
});
