import { test, beforeEach, after } from 'node:test';
import assert from 'node:assert/strict';

const { createSigninHarness } = await import('@/test-support/signin-harness');

const h = await createSigninHarness();
beforeEach(() => h.reset());
after(() => h.close());

test('a session from Google sign-in can read the current user', async () => {
    const res = await h.googleSignIn({
        sub: 'g1',
        email: 'alex@example.com',
        email_verified: true,
    });

    const me = await h.call('GET', '/api/user/me', { bearer: res.accessToken! });

    assert.equal(me.status, 200, me.text);
    assert.equal(me.body!.email, 'alex@example.com');
});

test('the current-user call also answers for a verified email and password account that signed in with Google', async () => {
    const { InvitedUser } = await import('@/db');
    const { accountIdForEmail } = await import('@/utils/account-id');
    const id = crypto.randomUUID();
    await InvitedUser.create({
        id,
        email: 'pw@example.com',
        user_name: 'pw',
        infra_id: [],
        roles: {},
        role: 'super_admin',
        password_hash: 'x',
        invited_by: id,
        email_verified_at: new Date(),
        account_id: accountIdForEmail('pw@example.com'),
        signup_method: 'email',
    } as never);
    const res = await h.googleSignIn({ sub: 'g2', email: 'pw@example.com', email_verified: true });

    const me = await h.call('GET', '/api/user/me', { bearer: res.accessToken! });

    assert.equal(me.status, 200, me.text);
    assert.equal(me.body!.id, id);
});

test('the current-user call refuses an unverified email sign-up', async () => {
    const { InvitedUser } = await import('@/db');
    const id = crypto.randomUUID();
    await InvitedUser.create({
        id,
        email: 'pending@example.com',
        user_name: 'pending',
        infra_id: [],
        roles: {},
        role: 'super_admin',
        password_hash: 'x',
        invited_by: id,
        signup_method: 'email',
    } as never);
    const { signAccessToken } = await import('@/utils/handle-token');

    const me = await h.call('GET', '/api/user/me', {
        bearer: signAccessToken({
            sub: id,
            email: 'pending@example.com',
            user_name: 'p',
            role: 'user',
        }),
    });

    assert.equal(me.status, 401);
});
