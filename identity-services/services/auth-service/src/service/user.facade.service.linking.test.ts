import { test, beforeEach, after } from 'node:test';
import assert from 'node:assert/strict';

const { createSigninHarness } = await import('@/test-support/signin-harness');
const { InvitedUser, User } = await import('@/db');
const { hashPassword } = await import('@/utils/handle-password');
const { personalOrgId } = await import('@/utils/org-id');
const { accountIdForEmail } = await import('@/utils/account-id');
const { SELF_SIGNUP_METHOD } = await import('@/types/self-signup');

const h = await createSigninHarness();
beforeEach(() => h.reset());
after(() => h.close());

const github = (email: string | null, emails: Parameters<typeof h.githubCallback>[0]['emails']) =>
    h.githubCallback({ id: 4242, login: 'octo', email, emails });

const verifiedList = (email: string) => [{ email, primary: true, verified: true }];

const passwordAccount = async (email: string, overrides: Record<string, unknown> = {}) => {
    const id = crypto.randomUUID();
    return InvitedUser.create({
        id,
        email,
        user_name: 'pw',
        infra_id: [],
        roles: {},
        role: 'super_admin',
        password_hash: await hashPassword('correct-horse-battery'),
        invited_by: id,
        is_authenticated: true,
        email_verified_at: new Date(),
        account_id: accountIdForEmail(email),
        signup_method: SELF_SIGNUP_METHOD,
        ...overrides,
    } as never);
};

test('a GitHub account whose email is unverified is not linked to anyone: it gets the noreply placeholder', async () => {
    const res = await github('victim@example.com', [
        { email: 'victim@example.com', primary: true, verified: false },
    ]);

    assert.equal(res.error, null);
    assert.equal(h.state.users.length, 1);
    assert.equal(h.state.users[0]!.email, '4242@users.noreply.github.com');
    assert.notEqual(h.state.users[0]!.account_id, accountIdForEmail('victim@example.com'));
});

test('a public profile email GitHub does not list as verified is not trusted', async () => {
    await github('victim@example.com', [
        { email: 'someone-else@example.com', primary: false, verified: true },
    ]);

    assert.equal(h.state.users[0]!.email, '4242@users.noreply.github.com');
});

test('when the verified-emails call fails the public email is not trusted and nothing is merged', async () => {
    const victim = await User.create({
        email: 'victim@example.com',
        user_name: 'victim',
        role: 'super_admin',
        infra_id: [],
        metadata: {},
        account_id: accountIdForEmail('victim@example.com'),
    } as never);

    const res = await github('victim@example.com', new Error('403'));

    assert.equal(res.error, null);
    assert.equal(h.state.users.length, 2);
    const attacker = h.state.users.find((u) => u.id !== victim.id)!;
    assert.equal(attacker.email, '4242@users.noreply.github.com');
    assert.equal((victim.metadata as { github?: unknown }).github, undefined);
});

test('a verified GitHub email binds to the Google-created account with that address', async () => {
    const google = await h.googleSignIn({
        sub: 'g-1',
        email: 'alex@example.com',
        email_verified: true,
        name: 'Alex',
    });

    const res = await github('alex@example.com', verifiedList('alex@example.com'));

    assert.equal(res.error, null);
    assert.equal(h.state.users.length, 1);
    const user = h.state.users[0]!;
    assert.equal((user.metadata as { github: { id: string } }).github.id, '4242');
    assert.equal(h.claimsOf({ body: { accessToken: google.accessToken } }).sub, user.id);
    const claims = JSON.parse(
        Buffer.from((res.accessToken as string).split('.')[1]!, 'base64url').toString(),
    );
    assert.equal(claims.sub, user.id);
    assert.equal(claims.org_id, personalOrgId(user.id as string));
});

test('a verified GitHub email cannot create a second credential next to a verified password account', async () => {
    await passwordAccount('alex@example.com');

    const res = await github('alex@example.com', verifiedList('alex@example.com'));

    assert.equal(res.error, 'account_exists');
    assert.equal(res.accessToken, null);
    assert.equal(h.state.users.length, 0);
});

test('pre-hijack: a verified GitHub sign-in retires an unverified email sign-up for the same address', async () => {
    const attacker = await passwordAccount('victim@example.com', {
        password_hash: await hashPassword('attacker-chosen-password'),
        email_verified_at: null,
        is_authenticated: false,
        account_id: null,
    });

    const res = await github('victim@example.com', verifiedList('victim@example.com'));

    assert.equal(res.error, null);
    assert.equal(
        h.state.invitedUsers.some((r) => r.id === attacker.id),
        false,
    );
    const login = await h.call('POST', '/api/v1/auth/login', {
        body: { email: 'victim@example.com', password: 'attacker-chosen-password' },
    });
    assert.equal(login.status, 401);
    assert.equal(h.state.users[0]!.account_id, accountIdForEmail('victim@example.com'));
});

test('an unverified GitHub email does not retire anyone else sign-up', async () => {
    const pending = await passwordAccount('victim@example.com', {
        email_verified_at: null,
        is_authenticated: false,
        account_id: null,
    });

    await github('victim@example.com', [
        { email: 'victim@example.com', primary: true, verified: false },
    ]);

    assert.equal(
        h.state.invitedUsers.some((r) => r.id === pending.id),
        true,
    );
});
