import { test, beforeEach, after } from 'node:test';
import assert from 'node:assert/strict';
import {
    FAKE_BITBUCKET_CLIENT_ID,
    FAKE_BITBUCKET_CLIENT_SECRET,
    FAKE_GITLAB_CLIENT_ID,
    FAKE_GITLAB_CLIENT_SECRET,
    startFakeSourceIdp,
    type FakeSourceProfile,
} from '@/test-support/fake-source-idp';

const idp = await startFakeSourceIdp();
process.env.GITLAB_SIGNIN_ENABLED = 'true';
process.env.GITLAB_CLIENT_ID = FAKE_GITLAB_CLIENT_ID;
process.env.GITLAB_CLIENT_SECRET = FAKE_GITLAB_CLIENT_SECRET;
process.env.GITLAB_BASE_URL = idp.url;
process.env.BITBUCKET_SIGNIN_ENABLED = 'true';
process.env.BITBUCKET_CLIENT_ID = FAKE_BITBUCKET_CLIENT_ID;
process.env.BITBUCKET_CLIENT_SECRET = FAKE_BITBUCKET_CLIENT_SECRET;
process.env.BITBUCKET_WEB_URL = idp.url;
process.env.BITBUCKET_API_URL = `${idp.url}/2.0`;

const { createSigninHarness } = await import('@/test-support/signin-harness');
const { InvitedUser, User } = await import('@/db');
const { accountIdForEmail } = await import('@/utils/account-id');
const { githubTokenKeys, openGithubToken, sourceTokenAad } =
    await import('@/utils/github-token-crypto');
const { generateLinkState } = await import('@/utils/oauth-state');
const { signAccessToken } = await import('@/utils/handle-token');
const { hashPassword } = await import('@/utils/handle-password');
const { SELF_SIGNUP_METHOD } = await import('@/types/self-signup');

const h = await createSigninHarness();
beforeEach(() => {
    h.reset();
    idp.tokenRequests.length = 0;
    idp.behavior.rejectRefresh = false;
    idp.behavior.profileOutage = false;
});
after(async () => {
    await h.close();
    await idp.close();
});

const profile = (email: string, over: Partial<FakeSourceProfile> = {}): FakeSourceProfile => ({
    id: `1${Buffer.from(email).toString('hex').slice(0, 8)}`.replace(/\D/g, '7'),
    username: 'alex',
    name: 'Alex Person',
    email,
    ...over,
});

const cookieOf = (res: { setCookie: string[] }) =>
    res.setCookie.map((c) => c.split(';')[0]).join('; ');

const signIn = async (providerId: string, who: FakeSourceProfile) => {
    const start = await h.call('GET', `/api/user/oauth/${providerId}/login`);
    const { code, state } = idp.authorize(start.location!, who);
    const res = await h.call(
        'GET',
        `/api/user/oauth/${providerId}/callback?code=${code}&state=${encodeURIComponent(state)}`,
        { cookie: cookieOf(start) },
    );
    const fragment = res.location?.split('#')[1];
    return {
        ...res,
        start,
        code,
        state,
        error: res.location ? new URL(res.location).searchParams.get('error') : null,
        accessToken: fragment ? new URLSearchParams(fragment).get('access_token') : null,
    };
};

const link = async (providerId: string, bearer: string, who: FakeSourceProfile) => {
    const begin = await h.call('POST', `/api/user/oauth/${providerId}/link`, { bearer });
    const ticketUrl = new URL((begin.body as { url: string }).url);
    const start = await h.call('GET', `${ticketUrl.pathname}${ticketUrl.search}`);
    const { code, state } = idp.authorize(start.location!, who);
    const res = await h.call(
        'GET',
        `/api/user/oauth/${providerId}/callback?code=${code}&state=${encodeURIComponent(state)}`,
        { cookie: cookieOf(start) },
    );
    const params = res.location ? new URL(res.location).searchParams : null;
    return {
        ...res,
        begin,
        start,
        linked: params?.get('source_linked') === providerId,
        error: params?.get('source_error') ?? null,
    };
};

const seedGithubUser = (email: string) =>
    User.create({
        email,
        user_name: 'gh-alex',
        role: 'super_admin',
        infra_id: [],
        metadata: { github: { id: '77' } },
        account_id: accountIdForEmail(email),
    });

const seedPasswordAccount = async (email: string, overrides: Record<string, unknown> = {}) => {
    const id = crypto.randomUUID();
    return InvitedUser.create({
        id,
        email,
        user_name: 'pw-alex',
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

const signedSession = (userId: string): string =>
    signAccessToken({ sub: userId, email: 'a@example.com', user_name: 'a', role: 'super_admin' });

const subOf = (accessToken: string | null): string => {
    assert.ok(accessToken, 'a session was expected');
    return (
        JSON.parse(Buffer.from(accessToken.split('.')[1]!, 'base64url').toString()) as {
            sub: string;
        }
    ).sub;
};

const connectionOf = (providerId: string) => {
    const event = h.state.registered.find((p) =>
        (p.source_connections as { provider: string }[] | undefined)?.some(
            (c) => c.provider === providerId,
        ),
    );
    return (event?.source_connections as Record<string, string | null>[] | undefined)?.[0];
};

for (const id of ['gitlab', 'bitbucket']) {
    test(`${id}: a new verified address creates one account and seals the connection for application-service`, async () => {
        const res = await signIn(id, profile('New@Example.com'));

        assert.equal(res.error, null);
        assert.equal(h.state.users.length, 1);
        const user = h.state.users[0]!;
        assert.equal(user.email, 'new@example.com');
        assert.equal(user.account_id, accountIdForEmail('new@example.com'));
        assert.equal(subOf(res.accessToken), user.id);
        assert.equal(h.state.identities.length, 1);
        assert.equal(h.state.identities[0]!.provider, id);

        const connection = connectionOf(id)!;
        assert.equal(connection.base_url, idp.url);
        assert.equal(connection.account_label, 'alex');
        const aad = sourceTokenAad(id);
        const access = openGithubToken(connection.sealed_token!, githubTokenKeys(), aad);
        const refresh = openGithubToken(connection.sealed_refresh_token!, githubTokenKeys(), aad);
        assert.match(access.token, /^at-/);
        assert.match(refresh.token, /^rt-/);
        assert.ok(new Date(connection.expires_at!).getTime() > Date.now() + 7000 * 1000);
        assert.throws(() => openGithubToken(connection.sealed_token!, githubTokenKeys()));
        assert.ok(!JSON.stringify(h.state.registered).includes(access.token));
    });

    test(`${id}: lands on an existing GitHub account with the same verified email`, async () => {
        const github = await seedGithubUser('alex@example.com');

        const res = await signIn(id, profile('alex@example.com'));

        assert.equal(res.error, null);
        assert.equal(h.state.users.length, 1);
        assert.equal(subOf(res.accessToken), github.id);
        assert.equal(h.state.identities.length, 1);
        assert.ok(connectionOf(id));
    });

    test(`${id}: signs in as a verified email-and-password account with that email`, async () => {
        const password = await seedPasswordAccount('alex@example.com');

        const res = await signIn(id, profile('alex@example.com'));

        assert.equal(res.error, null);
        assert.equal(h.state.users.length, 0);
        assert.equal(subOf(res.accessToken), password.id);
    });

    test(`${id}: an unconfirmed email is refused and nothing is written`, async () => {
        const res = await signIn(id, profile('alex@example.com', { confirmed: false }));

        assert.equal(res.error, 'oauth_email_unverified');
        assert.equal(res.accessToken, null);
        assert.equal(h.state.users.length, 0);
        assert.equal(h.state.identities.length, 0);
        assert.equal(h.state.registered.length, 0);
    });

    test(`${id}: a callback without the state cookie, or with a forged or foreign state, never reaches the token endpoint`, async () => {
        const start = await h.call('GET', `/api/user/oauth/${id}/login`);
        const { code, state } = idp.authorize(start.location!, profile('alex@example.com'));
        const callback = (query: string, cookie?: string) =>
            h.call('GET', `/api/user/oauth/${id}/callback?code=${code}&state=${query}`, { cookie });
        const errorOf = (r: { location: string | null }) =>
            new URL(r.location!).searchParams.get('error');

        assert.equal(errorOf(await callback(encodeURIComponent(state))), 'oauth_state');
        const forged = `${state.slice(0, -2)}xx`;
        assert.equal(
            errorOf(
                await callback(encodeURIComponent(forged), cookieOf(start).replace(state, forged)),
            ),
            'oauth_state',
        );
        assert.equal(
            errorOf(
                await callback(encodeURIComponent(state), cookieOf(start).replace(state, 'other')),
            ),
            'oauth_state',
        );
        assert.equal(idp.tokenRequests.length, 0);
        assert.equal(h.state.users.length, 0);
    });

    test(`${id}: a used code and a replayed callback do not sign anyone in twice`, async () => {
        const first = await signIn(id, profile('alex@example.com'));
        assert.equal(first.error, null);

        const replay = await h.call(
            'GET',
            `/api/user/oauth/${id}/callback?code=${first.code}&state=${encodeURIComponent(first.state)}`,
            { cookie: cookieOf(first.start) },
        );

        assert.equal(new URL(replay.location!).searchParams.get('error'), 'oauth_failed');
        assert.equal(h.state.users.length, 1);
    });

    test(`${id}: a signed-in account connects the provider and the identity is bound to that row`, async () => {
        const github = await seedGithubUser('alex@example.com');
        const bearer = signedSession(github.id);

        const res = await link(id, bearer, profile('someone-else@example.com'));

        assert.equal(res.error, null);
        assert.equal(res.linked, true);
        assert.equal(h.state.identities.length, 1);
        assert.equal(h.state.identities[0]!.credential_id, github.id);
        assert.ok(connectionOf(id));
        assert.equal(h.state.users.length, 1);
    });

    test(`${id}: connecting refuses an identity held by another account and a second identity on one account`, async () => {
        const first = await seedGithubUser('first@example.com');
        const second = await User.create({
            email: 'second@example.com',
            user_name: 'second',
            role: 'super_admin',
            infra_id: [],
            metadata: {},
            account_id: accountIdForEmail('second@example.com'),
        });
        const theirs = profile('first-external@example.com', { id: '5551' });
        assert.equal((await link(id, signedSession(first.id), theirs)).linked, true);

        const taken = await link(id, signedSession(second.id), theirs);
        assert.equal(taken.error, 'oauth_in_use');

        const other = await link(
            id,
            signedSession(first.id),
            profile('x@example.com', { id: '5552' }),
        );
        assert.equal(other.error, 'oauth_other_account');
        assert.equal(h.state.identities.length, 1);
    });

    test(`${id}: a link start ticket that is not a signed link state is refused`, async () => {
        const res = await h.call('GET', `/api/user/oauth/${id}/link/start?ticket=nonsense`);

        assert.match(res.location!, /source_error=oauth_state/);
        assert.equal(res.setCookie.length, 0);
    });

    test(`${id}: a login state cannot complete a link and a link state cannot sign in`, async () => {
        const github = await seedGithubUser('alex@example.com');
        const start = await h.call('GET', `/api/user/oauth/${id}/login`);
        const { code, state } = idp.authorize(start.location!, profile('p@example.com'));
        const plainAsLink = await h.call(
            'GET',
            `/api/user/oauth/${id}/callback?code=${code}&state=${encodeURIComponent(state)}`,
            { cookie: cookieOf(start).replace(state, generateLinkState(github.id)) },
        );
        assert.equal(new URL(plainAsLink.location!).searchParams.get('error'), 'oauth_state');

        const ticket = generateLinkState(github.id);
        const forgedCookie = `${id}_oauth_state=${encodeURIComponent(ticket)}`;
        const wrongOrigin = await h.call(
            'GET',
            `/api/user/oauth/${id}/callback?code=${code}&state=${encodeURIComponent(ticket)}`,
            { cookie: `${forgedCookie.slice(0, -3)}abc` },
        );
        assert.match(wrongOrigin.location!, /source_error=oauth_state/);
        assert.equal(h.state.identities.length, 0);
    });

    test(`${id}: an unknown provider id redirects to oauth_unavailable`, async () => {
        const res = await h.call('GET', '/api/user/oauth/nope/login');

        assert.match(res.location!, /error=oauth_unavailable/);
    });
}

test('GET /auth/methods lists every enabled method with id and label', async () => {
    const res = await h.call('GET', '/api/v1/auth/methods');

    const ids = (res.body!.methods as { id: string; label: string; login_path: string }[]).map(
        (m) => `${m.id}:${m.label}:${m.login_path}`,
    );
    assert.deepEqual(ids, [
        'github:GitHub:/api/user/login',
        'google:Google:/api/user/google/login',
        'gitlab:GitLab:/api/user/oauth/gitlab/login',
        'bitbucket:Bitbucket:/api/user/oauth/bitbucket/login',
    ]);
    assert.equal(res.body!.github, true);
    assert.equal(res.body!.google, true);
});

test('GitLab sends an S256 challenge and the matching verifier; Bitbucket authenticates the token call with Basic', async () => {
    await signIn('gitlab', profile('a@example.com'));
    await signIn('bitbucket', profile('b@example.com'));

    const gitlab = idp.tokenRequests.find((r) => r.provider === 'gitlab')!;
    assert.ok(gitlab.codeVerifierSeen && gitlab.codeVerifierSeen.length >= 43);
    const bitbucket = idp.tokenRequests.find((r) => r.provider === 'bitbucket')!;
    assert.equal(bitbucket.codeVerifierSeen, null);
    assert.match(bitbucket.basicAuth!, /^Basic /);
});

test('the internal refresh endpoint rotates tokens, reports a rejected token as 400 and needs the internal token', async () => {
    await signIn('gitlab', profile('a@example.com'));
    const connection = connectionOf('gitlab')!;
    const refreshToken = openGithubToken(
        connection.sealed_refresh_token!,
        githubTokenKeys(),
        sourceTokenAad('gitlab'),
    ).token;

    const ok = await h.call('POST', '/api/v1/user/oauth/gitlab/refresh', {
        body: { refresh_token: refreshToken },
    });
    assert.equal(ok.status, 200);
    assert.match(ok.body!.access_token as string, /^at-/);
    assert.notEqual(ok.body!.refresh_token, refreshToken);

    const reused = await h.call('POST', '/api/v1/user/oauth/gitlab/refresh', {
        body: { refresh_token: refreshToken },
    });
    assert.equal(reused.status, 400);
    assert.equal(reused.body!.code, 'refresh_rejected');

    const anonymous = await h.callAnonymous('POST', '/api/v1/user/oauth/gitlab/refresh', {
        refresh_token: refreshToken,
    });
    assert.equal(anonymous.status, 401);
});
