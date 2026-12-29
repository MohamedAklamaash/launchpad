import { test, mock } from 'node:test';
import assert from 'node:assert/strict';

const { createHarness } = await import('@/test-support/org-invitation-harness');
const { USER_ROLE } = await import('@/types/auth.invited_user.types');
const { InvitedUserService } = await import('@/service/invited-users/inviter-user.crud.service');

const INFRA = '22222222-2222-4222-8222-222222222222';
const registerBody = {
    email: 'victim@example.com',
    password: 'a-long-test-secret-9',
    user_name: 'victim',
    infra_id: INFRA,
    role: 'user',
};

test('flag on: list and remove of legacy invited users are plain 404s, even without credentials', async () => {
    const h = await createHarness();
    try {
        const id = '11111111-1111-4111-8111-111111111111';
        for (const [method, path] of [
            ['GET', '/auth/invited-users'],
            ['DELETE', `/auth/invited-users/${id}`],
        ]) {
            const res = await h.call(method, path);
            assert.equal(res.status, 404, `${method} ${path}`);
            assert.deepEqual(res.body, { message: 'Not Found' });
        }
    } finally {
        await h.close();
    }
});

test('flag on: re-inviting an existing email never echoes the stored row', async () => {
    const h = await createHarness();
    const admin = h.addCredential('users');
    Object.assign(admin, { infra_id: [INFRA] });
    const registerSpy = mock.method(InvitedUserService.prototype, 'register', async () => ({
        user: {
            id: 'existing-row-id',
            email: registerBody.email,
            user_name: 'victim',
            role: 'admin',
            infra_id: ['other-infra', INFRA],
            invited_by: 'someone-else',
            created_at: new Date(),
        },
        otp: '123456',
        preExisting: true,
    }));
    try {
        const res = await h.call('POST', '/auth/register', {
            bearer: h.tokenFor(admin, { role: USER_ROLE.SUPER_ADMIN }),
            body: registerBody,
        });
        assert.equal(res.status, 201);
        assert.deepEqual(res.body?.user, { email: registerBody.email });
        assert.equal(registerSpy.mock.callCount(), 1);
    } finally {
        registerSpy.mock.restore();
        await h.close();
    }
});
