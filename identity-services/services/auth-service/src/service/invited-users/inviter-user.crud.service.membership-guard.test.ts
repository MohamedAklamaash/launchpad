import { test, mock } from 'node:test';
import assert from 'node:assert/strict';

const { createHarness } = await import('@/test-support/org-invitation-harness');
const { HttpError } = await import('@launchpad/common');
const { sequelize } = await import('@/db/sequalize');
const { InvitedUser, UserOTP, RefreshToken, Membership } = await import('@/db');
const { InvitedUserService } = await import('@/service/invited-users/inviter-user.crud.service');

const INFRA = 'infra-1';
const service = new InvitedUserService();

const withCredential = async (accountId: string | null, activeMemberships: number) => {
    const h = await createHarness();
    const destroy = mock.fn(async () => undefined);
    const target = {
        id: 'user-1',
        account_id: accountId,
        roles: { [INFRA]: 'admin' },
        destroy,
    };
    const mocks = [
        mock.method(sequelize, 'transaction', async (cb: (t: object) => unknown) =>
            cb({ LOCK: { UPDATE: 'UPDATE' } }),
        ),
        mock.method(InvitedUser, 'findByPk', async () => target),
        mock.method(Membership, 'count', async () => activeMemberships),
        mock.method(UserOTP, 'destroy', async () => 0),
        mock.method(RefreshToken, 'destroy', async () => 0),
    ];
    return {
        destroy,
        close: async () => {
            mocks.forEach((m) => m.mock.restore());
            await h.close();
        },
    };
};

test('removing a credential that still has an active org membership is refused and keeps the row', async () => {
    const ctx = await withCredential('account-1', 1);
    try {
        await assert.rejects(
            service.removeFromOrg([INFRA], 'user-1', []),
            (e: unknown) => e instanceof HttpError && e.statusCode === 409,
        );
        assert.equal(ctx.destroy.mock.callCount(), 0);
    } finally {
        await ctx.close();
    }
});

test('removing a credential with no active membership still deletes it', async () => {
    const ctx = await withCredential('account-1', 0);
    try {
        const result = await service.removeFromOrg([INFRA], 'user-1', []);
        assert.deepEqual(result, { removed: true, deleted_account: true });
        assert.equal(ctx.destroy.mock.callCount(), 1);
    } finally {
        await ctx.close();
    }
});

test('register refuses to touch a credential already linked to an account (flag on)', async () => {
    const h = await createHarness();
    const save = mock.fn(async () => undefined);
    const mocks = [
        mock.method(sequelize, 'transaction', async (cb: (t: object) => unknown) => cb({})),
        mock.method(InvitedUser, 'findOne', async () => ({
            id: 'user-1',
            account_id: 'account-1',
            is_authenticated: true,
            roles: {},
            save,
        })),
    ];
    try {
        await assert.rejects(
            service.register(
                {
                    email: 'a@example.com',
                    password: 'a-long-test-secret-9',
                    user_name: 'a',
                    infra_id: INFRA,
                    // eslint-disable-next-line @typescript-eslint/no-explicit-any
                    role: 'user' as any,
                },
                'super-1',
            ),
            (e: unknown) => e instanceof HttpError && e.statusCode === 409,
        );
        assert.equal(save.mock.callCount(), 0);
    } finally {
        mocks.forEach((m) => m.mock.restore());
        await h.close();
    }
});
