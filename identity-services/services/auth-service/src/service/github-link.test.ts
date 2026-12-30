import { test, beforeEach, after, mock } from 'node:test';
import assert from 'node:assert/strict';

const { createSigninHarness } = await import('@/test-support/signin-harness');
const { InvitedUser, User, AuthIdentity } = await import('@/db');
const { hashPassword } = await import('@/utils/handle-password');
const { accountIdForEmail } = await import('@/utils/account-id');
const { SELF_SIGNUP_METHOD } = await import('@/types/self-signup');
const { generateOAuthState, generateLinkState } = await import('@/utils/oauth-state');
const { signAccessToken } = await import('@/utils/handle-token');

const h = await createSigninHarness();
beforeEach(() => h.reset());
after(() => h.close());

const PASSWORD = 'correct-horse-battery';

const profile = (overrides: Record<string, unknown> = {}) => ({
    id: 7001,
    login: 'octo-link',
    email: null as string | null,
    emails: [] as { email: string; primary: boolean; verified: boolean }[],
    ...overrides,
});

const seedPasswordAccount = async (email: string) => {
    const id = crypto.randomUUID();
    return InvitedUser.create({
        id,
        email,
        user_name: 'pw-alex',
        infra_id: [],
        roles: {},
        role: 'super_admin',
        password_hash: await hashPassword(PASSWORD),
        invited_by: id,
        is_authenticated: true,
        email_verified_at: new Date(),
        account_id: accountIdForEmail(email),
        signup_method: SELF_SIGNUP_METHOD,
    } as never);
};

const passwordSession = async (email: string) => {
    const res = await h.call('POST', '/api/v1/auth/login', { body: { email, password: PASSWORD } });
    return res.body!.accessToken as string;
};

const googleSession = async (email: string) => {
    const res = await h.googleSignIn({ sub: `sub-${email}`, email, email_verified: true });
    assert.equal(res.error, null);
    return res.accessToken!;
};

const githubOf = (row: object) =>
    ((row as { metadata?: unknown }).metadata as { github?: Record<string, unknown> } | null)
        ?.github;

test('a password account connects GitHub onto its own row: no second account, token sealed', async () => {
    const password = await seedPasswordAccount('alex@example.com');
    const bearer = await passwordSession('alex@example.com');

    const res = await h.githubLink(bearer, profile());

    assert.equal(res.linked, true);
    assert.equal(h.state.users.length, 0);
    assert.equal(githubOf(password)?.id, '7001');
    assert.equal(githubOf(password)?.username, 'octo-link');
    assert.match(String(githubOf(password)?.token), /^enc:v1:/);
    assert.equal(h.state.identities.length, 1);
    assert.equal(h.state.identities[0]!.credential_table, 'invited_users');
    const published = h.state.registered.at(-1)!;
    assert.equal(published.id, password.id);
    assert.match(
        String((published.metadata as { github: { token: string } }).github.token),
        /^enc:v1:/,
    );
});

test('/me shows the linked GitHub name to a password account, never the token, and says it has a password', async () => {
    await seedPasswordAccount('alex@example.com');
    const bearer = await passwordSession('alex@example.com');
    await h.githubLink(bearer, profile());

    const me = await h.call('GET', '/api/user/me', { bearer });

    assert.equal(me.status, 200);
    assert.equal(me.body!.has_password, true);
    assert.equal(
        (me.body!.metadata as { github: { username: string } }).github.username,
        'octo-link',
    );
    assert.equal(me.text.includes('enc:v1'), false);
});

test('a Google-created account connects GitHub onto its own row even when the GitHub email differs', async () => {
    const bearer = await googleSession('gina@example.com');
    const user = h.state.users[0]!;

    const res = await h.githubLink(
        bearer,
        profile({
            email: 'gina.work@example.org',
            emails: [{ email: 'gina.work@example.org', primary: true, verified: true }],
        }),
    );

    assert.equal(res.linked, true);
    assert.equal(h.state.users.length, 1);
    assert.equal(githubOf(user)?.id, '7001');
    assert.equal(user.email, 'gina@example.com');
});

test('GitHub sign-in after linking signs in as the password account, not a new one', async () => {
    const password = await seedPasswordAccount('alex@example.com');
    await h.githubLink(await passwordSession('alex@example.com'), profile());

    const res = await h.githubCallback(
        profile({
            email: 'someone-else@example.org',
            emails: [{ email: 'someone-else@example.org', primary: true, verified: true }],
        }),
    );

    assert.equal(res.error, null);
    const claims = JSON.parse(Buffer.from(res.accessToken!.split('.')[1]!, 'base64url').toString());
    assert.equal(claims.sub, password.id);
    assert.equal(h.state.users.length, 0);
});

test('a GitHub account already used by another Launchpad account is refused and nothing is written', async () => {
    await h.githubCallback(
        profile({
            email: 'first@example.com',
            emails: [{ email: 'first@example.com', primary: true, verified: true }],
        }),
    );
    const owner = h.state.users[0]!;
    const password = await seedPasswordAccount('alex@example.com');

    const res = await h.githubLink(await passwordSession('alex@example.com'), profile());

    assert.equal(res.linked, false);
    assert.equal(res.error, 'github_in_use');
    assert.equal(githubOf(password), undefined);
    assert.equal(h.state.identities.length, 0);
    assert.equal(githubOf(owner)?.id, '7001');
});

test("a GitHub whose verified email is another account's address is refused", async () => {
    await seedPasswordAccount('alex@example.com');
    await googleSession('gina@example.com');

    const res = await h.githubLink(
        await passwordSession('alex@example.com'),
        profile({
            email: 'gina@example.com',
            emails: [{ email: 'gina@example.com', primary: true, verified: true }],
        }),
    );

    assert.equal(res.error, 'github_in_use');
    assert.equal(h.state.identities.filter((i) => i.provider === 'github').length, 0);
});

test('an account already linked to one GitHub cannot take a second', async () => {
    await seedPasswordAccount('alex@example.com');
    const bearer = await passwordSession('alex@example.com');
    await h.githubLink(bearer, profile());

    const res = await h.githubLink(bearer, profile({ id: 9002, login: 'another' }));

    assert.equal(res.error, 'github_other_account');
    assert.equal(h.state.identities.length, 1);
    assert.equal(h.state.identities[0]!.subject, '7001');
});

test('linking the same GitHub again refreshes the token on the same row', async () => {
    await seedPasswordAccount('alex@example.com');
    const bearer = await passwordSession('alex@example.com');
    await h.githubLink(bearer, profile());

    const res = await h.githubLink(bearer, profile());

    assert.equal(res.linked, true);
    assert.equal(h.state.identities.length, 1);
});

test('the link start needs a signed-in session', async () => {
    const anonymous = await h.call('POST', '/api/user/github/link');
    const forged = await h.call('POST', '/api/user/github/link', { bearer: 'not-a-jwt' });

    assert.equal(anonymous.status, 401);
    assert.equal(forged.status, 401);
});

test('a callback without the state cookie, with a login state, or with a forged state is refused', async () => {
    const password = await seedPasswordAccount('alex@example.com');
    const bearer = await passwordSession('alex@example.com');
    const begin = await h.call('POST', '/api/user/github/link', { bearer });
    const ticket = new URL((begin.body as { url: string }).url).searchParams.get('ticket')!;
    const loginState = generateOAuthState();
    const forgedState = generateLinkState(password.id).replace(/.$/, (c) =>
        c === 'a' ? 'b' : 'a',
    );

    const attempts = [
        { state: ticket, cookie: '' },
        { state: loginState, cookie: `github_link_state=${loginState}` },
        { state: forgedState, cookie: `github_link_state=${forgedState}` },
        { state: ticket, cookie: `github_link_state=${generateLinkState(password.id)}` },
    ];
    for (const { state, cookie } of attempts) {
        const res = await h.call(
            'GET',
            `/api/user/callback/link?code=c&state=${encodeURIComponent(state)}`,
            { cookie },
        );
        assert.match(res.location!, /github_error=oauth_state/);
    }
    assert.equal(githubOf(password), undefined);
});

test('a link state signed for one account cannot be used by another browser session cookie-less', async () => {
    const victim = await seedPasswordAccount('victim@example.com');
    const attackerState = generateLinkState(crypto.randomUUID());

    const res = await h.call(
        'GET',
        `/api/user/callback/link?code=c&state=${encodeURIComponent(attackerState)}`,
    );

    assert.match(res.location!, /github_error=oauth_state/);
    assert.equal(githubOf(victim), undefined);
});

test('a start ticket that is not a signed link state is refused', async () => {
    const res = await h.call('GET', '/api/user/github/link/start?ticket=forged.1.2.3');

    assert.match(res.location!, /github_error=oauth_state/);
    assert.equal(res.setCookie.length, 0);
});

const ticketFor = async (bearer: string) => {
    const begin = await h.call('POST', '/api/user/github/link', { bearer });
    const url = new URL((begin.body as { url: string }).url);
    return `${url.pathname}${url.search}`;
};

test('a start ticket works once: a copy taken from a log cannot start a second link', async () => {
    await seedPasswordAccount('alex@example.com');
    const path = await ticketFor(await passwordSession('alex@example.com'));

    const first = await h.call('GET', path);
    const replay = await h.call('GET', path);

    assert.match(first.location!, /\/login\/oauth\/authorize/);
    assert.equal(first.setCookie.length, 1);
    assert.match(replay.location!, /github_error=oauth_state/);
    assert.equal(replay.setCookie.length, 0);
});

test('a start ticket older than a minute is refused', async () => {
    const password = await seedPasswordAccount('alex@example.com');
    const realNow = Date.now;
    const clock = mock.method(Date, 'now', () => realNow() - 120_000);
    const stale = generateLinkState(password.id);
    clock.mock.restore();

    const res = await h.call(
        'GET',
        `/api/user/github/link/start?ticket=${encodeURIComponent(stale)}`,
    );

    assert.match(res.location!, /github_error=oauth_state/);
    assert.equal(res.setCookie.length, 0);
});

test('the start hop fails closed when the single-use record cannot be made', async () => {
    await seedPasswordAccount('alex@example.com');
    const path = await ticketFor(await passwordSession('alex@example.com'));
    h.state.redisDown = true;

    const res = await h.call('GET', path);

    assert.match(res.location!, /github_error=oauth_state/);
    assert.equal(res.setCookie.length, 0);
});

test('a link state whose account is gone is refused', async () => {
    const ghost = generateLinkState(crypto.randomUUID());
    const res = await h.withGithub(profile(), () =>
        h.call('GET', `/api/user/callback/link?code=c&state=${encodeURIComponent(ghost)}`, {
            cookie: `github_link_state=${ghost}`,
        }),
    );

    assert.match(res.location!, /github_error=link_no_account/);
});

test('an unverified password account cannot connect GitHub', async () => {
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
        is_authenticated: false,
        email_verified_at: null,
    } as never);
    const token = signAccessToken({
        sub: id,
        email: 'pending@example.com',
        user_name: 'pending',
        role: 'super_admin',
    });

    const res = await h.githubLink(token, profile());

    assert.equal(res.error, 'link_no_account');
    assert.equal(h.state.identities.length, 0);
});

test('disconnecting from a password account removes the token, the GitHub identity and the sign-in binding', async () => {
    const password = await seedPasswordAccount('alex@example.com');
    const bearer = await passwordSession('alex@example.com');
    await h.githubLink(bearer, profile());

    const res = await h.call('DELETE', '/api/user/github/link', { bearer });

    assert.equal(res.status, 204);
    assert.equal(githubOf(password), undefined);
    assert.equal(h.state.identities.length, 0);
    const published = h.state.registered.at(-1)!;
    assert.deepEqual(published.metadata, {});
    assert.equal(
        await AuthIdentity.findOne({ where: { provider: 'github', subject: '7001' } }),
        null,
    );
});

test('disconnecting from a GitHub-signed-in account drops only the token and keeps the sign-in binding', async () => {
    const signedIn = await h.githubCallback(
        profile({
            email: 'octo@example.com',
            emails: [{ email: 'octo@example.com', primary: true, verified: true }],
        }),
    );
    const user = h.state.users[0]!;

    const res = await h.call('DELETE', '/api/user/github/link', { bearer: signedIn.accessToken! });

    assert.equal(res.status, 204);
    assert.equal(githubOf(user)?.token, undefined);
    assert.equal(githubOf(user)?.id, '7001');
    assert.equal(h.state.users.length, 1);
    assert.equal(await User.findOne({ where: { email: 'octo@example.com' } }), user);
});

test('disconnect needs a signed-in session', async () => {
    const res = await h.call('DELETE', '/api/user/github/link');

    assert.equal(res.status, 401);
});
