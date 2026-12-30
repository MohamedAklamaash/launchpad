import { test, beforeEach, after } from 'node:test';
import assert from 'node:assert/strict';

const { createSigninHarness } = await import('@/test-support/signin-harness');
const { InvitedUser, User } = await import('@/db');
const { env } = await import('@/config/env');
const { hashPassword } = await import('@/utils/handle-password');
const { personalOrgId } = await import('@/utils/org-id');
const { accountIdForEmail } = await import('@/utils/account-id');
const { SELF_SIGNUP_METHOD } = await import('@/types/self-signup');

const h = await createSigninHarness();
beforeEach(() => h.reset());
after(() => h.close());

const identity = (email: string, overrides: Record<string, unknown> = {}) => ({
    sub: `sub-${email}`,
    email,
    email_verified: true,
    name: 'Alex Person',
    ...overrides,
});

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

const sessionClaims = (accessToken: string | null) => {
    assert.ok(accessToken, 'a session was expected');
    return JSON.parse(Buffer.from(accessToken.split('.')[1]!, 'base64url').toString()) as {
        sub: string;
        org_id?: string;
        account_id?: string;
    };
};

test('a new verified Google address creates one account, one personal org and one registered event', async () => {
    const res = await h.googleSignIn(identity('New@Example.com'));

    assert.equal(res.error, null);
    assert.equal(h.state.users.length, 1);
    const user = h.state.users[0]!;
    assert.equal(user.email, 'new@example.com');
    assert.equal(user.account_id, accountIdForEmail('new@example.com'));
    const claims = sessionClaims(res.accessToken);
    assert.equal(claims.sub, user.id);
    assert.equal(claims.org_id, personalOrgId(user.id));
    assert.equal(claims.account_id, user.account_id);
    assert.equal(h.orgStore.orgs.get(personalOrgId(user.id))?.owner_account_id, user.account_id);
    assert.equal(h.state.registered.length, 1);
    assert.equal(h.state.identities.length, 1);
});

test('only a Google-hosted picture is kept as the avatar', async () => {
    await h.googleSignIn(
        identity('hosted@example.com', { picture: 'https://lh3.googleusercontent.com/a/x' }),
    );
    await h.googleSignIn(
        identity('elsewhere@example.com', { picture: 'https://tracker.example.com/p.png' }),
    );
    await h.googleSignIn(
        identity('insecure@example.com', { picture: 'http://lh3.googleusercontent.com/a/x' }),
    );

    const byEmail = (email: string) => h.state.users.find((u) => u.email === email)!;
    assert.equal(
        byEmail('hosted@example.com').profile_url,
        'https://lh3.googleusercontent.com/a/x',
    );
    assert.equal(byEmail('elsewhere@example.com').profile_url, undefined);
    assert.equal(byEmail('insecure@example.com').profile_url, undefined);
});

test('signing in again with the same Google subject reuses the row even if Google now reports another address', async () => {
    const first = await h.googleSignIn(identity('first@example.com', { sub: 'stable-sub' }));
    const second = await h.googleSignIn(identity('renamed@example.com', { sub: 'stable-sub' }));

    assert.equal(h.state.users.length, 1);
    assert.equal(sessionClaims(second.accessToken).sub, sessionClaims(first.accessToken).sub);
});

test('Google onto a GitHub account with the same verified email lands in the same account and org scope', async () => {
    const github = await seedGithubUser('alex@example.com');

    const res = await h.googleSignIn(identity('alex@example.com'));

    assert.equal(res.error, null);
    assert.equal(h.state.users.length, 1);
    const claims = sessionClaims(res.accessToken);
    assert.equal(claims.sub, github.id);
    assert.equal(claims.account_id, accountIdForEmail('alex@example.com'));
    assert.equal(claims.org_id, personalOrgId(github.id));
});

test('Google onto a verified email-and-password account signs in as that same account', async () => {
    const password = await seedPasswordAccount('alex@example.com');

    const res = await h.googleSignIn(identity('alex@example.com'));

    assert.equal(res.error, null);
    assert.equal(h.state.users.length, 0);
    const claims = sessionClaims(res.accessToken);
    assert.equal(claims.sub, password.id);
    assert.equal(claims.account_id, accountIdForEmail('alex@example.com'));
    assert.equal(claims.org_id, personalOrgId(password.id));
    assert.equal(h.state.identities[0]!.credential_table, 'invited_users');
});

test('the password session and the Google session for one address share one org scope', async () => {
    const password = await seedPasswordAccount('alex@example.com');
    const login = await h.call('POST', '/api/v1/auth/login', {
        body: { email: 'alex@example.com', password: 'correct-horse-battery' },
    });
    const google = await h.googleSignIn(identity('alex@example.com'));

    const viaPassword = h.claimsOf(login);
    const viaGoogle = sessionClaims(google.accessToken);
    assert.equal(viaPassword.sub, password.id);
    assert.equal(viaGoogle.sub, viaPassword.sub);
    assert.equal(viaGoogle.org_id, viaPassword.org_id);
    assert.equal(viaGoogle.account_id, viaPassword.account_id);
});

test('a legacy User row with no account_id is linked, not refused, and signs in as itself', async () => {
    const legacy = await User.create({
        email: 'alex@example.com',
        user_name: 'legacy',
        role: 'super_admin',
        infra_id: [],
        metadata: { github: { id: '9' } },
    } as never);

    const res = await h.googleSignIn(identity('alex@example.com'));

    assert.equal(res.error, null);
    assert.equal(h.state.users.length, 1);
    const claims = sessionClaims(res.accessToken);
    assert.equal(claims.sub, legacy.id);
    assert.equal(claims.account_id, accountIdForEmail('alex@example.com'));
    assert.equal(legacy.account_id, accountIdForEmail('alex@example.com'));
    assert.equal(h.state.identities.length, 1);
});

test('a verified password row that was never linked to an account is linked and signs in as itself', async () => {
    const password = await seedPasswordAccount('alex@example.com', { account_id: null });

    const res = await h.googleSignIn(identity('alex@example.com'));

    assert.equal(res.error, null);
    assert.equal(sessionClaims(res.accessToken).sub, password.id);
    assert.equal(password.account_id, accountIdForEmail('alex@example.com'));
});

test('a legacy User row is still refused when another row already holds the account', async () => {
    await seedPasswordAccount('alex@example.com');
    await User.create({
        email: 'alex@example.com',
        user_name: 'legacy',
        role: 'super_admin',
        infra_id: [],
        metadata: {},
    } as never);

    const res = await h.googleSignIn(identity('alex@example.com'));

    assert.equal(res.error, 'account_conflict');
    assert.equal(res.accessToken, null);
    assert.equal(h.state.identities.length, 0);
});

test('a row linked to a different account is refused, never re-pointed', async () => {
    await User.create({
        email: 'alex@example.com',
        user_name: 'elsewhere',
        role: 'super_admin',
        infra_id: [],
        metadata: {},
        account_id: crypto.randomUUID(),
    } as never);

    const res = await h.googleSignIn(identity('alex@example.com'));

    assert.equal(res.error, 'account_conflict');
    assert.equal(res.accessToken, null);
});

test('a second Google subject for an already linked account is refused', async () => {
    await h.googleSignIn(identity('alex@example.com', { sub: 'google-one' }));

    const res = await h.googleSignIn(identity('alex@example.com', { sub: 'google-two' }));

    assert.equal(res.error, 'account_conflict');
    assert.equal(res.accessToken, null);
    assert.equal(h.state.identities.length, 1);
});

test('pre-hijack: an unverified email sign-up cannot be used once the owner proves the address with Google', async () => {
    const attacker = await seedPasswordAccount('victim@example.com', {
        password_hash: await hashPassword('attacker-chosen-password'),
        email_verified_at: null,
        is_authenticated: false,
        account_id: null,
    });
    await h.call('POST', '/api/v1/auth/signup', {
        body: { email: 'victim@example.com', user_name: 'Victim' },
    });
    await h.waitForJobs(1);

    const res = await h.googleSignIn(identity('victim@example.com', { name: 'Victim' }));

    assert.equal(res.error, null);
    assert.equal(
        h.state.invitedUsers.some((r) => r.id === attacker.id),
        false,
    );
    assert.equal(
        h.state.otps.some((o) => o.invited_user_id === attacker.id),
        false,
    );
    const attackerLogin = await h.call('POST', '/api/v1/auth/login', {
        body: { email: 'victim@example.com', password: 'attacker-chosen-password' },
    });
    assert.equal(attackerLogin.status, 401);
    assert.equal(h.state.users.length, 1);
    assert.equal(sessionClaims(res.accessToken).sub, h.state.users[0]!.id);
});

test('an unverified legacy invitation row is left alone when the owner signs in with Google', async () => {
    const legacy = await seedPasswordAccount('alex@example.com', {
        email_verified_at: null,
        is_authenticated: false,
        account_id: null,
        signup_method: null,
    });

    const res = await h.googleSignIn(identity('alex@example.com'));

    assert.equal(res.error, null);
    assert.equal(
        h.state.invitedUsers.some((r) => r.id === legacy.id),
        true,
    );
    assert.equal(h.state.users.length, 1);
});

test('an unverified Google email is rejected before any row exists', async () => {
    for (const email_verified of [false, 'false', undefined as unknown as boolean]) {
        const res = await h.googleSignIn(identity('alex@example.com', { email_verified }));

        assert.equal(res.error, 'google_email_unverified', String(email_verified));
        assert.equal(res.accessToken, null);
    }
    assert.equal(h.state.users.length, 0);
    assert.equal(h.state.identities.length, 0);
    assert.equal(h.state.refreshTokens.length, 0);
});

test('an unverified Google email cannot sign into an existing verified account', async () => {
    await seedGithubUser('alex@example.com');

    const res = await h.googleSignIn(identity('alex@example.com', { email_verified: false }));

    assert.equal(res.error, 'google_email_unverified');
    assert.equal(res.accessToken, null);
    assert.equal(h.state.identities.length, 0);
});

const rejectedTokens: [string, Record<string, unknown>, string][] = [
    ['wrong audience', { audience: 'someone-elses-client' }, 'oauth_failed'],
    ['wrong issuer', { issuer: 'https://evil.example.com' }, 'oauth_failed'],
    ['expired', { expiresInSeconds: -3600 }, 'oauth_failed'],
    ['signed by another key', { signWithOtherKey: true }, 'oauth_failed'],
    ['alg none', { algorithm: 'none' }, 'oauth_failed'],
    ['HS256 keyed with the public JWK', { algorithm: 'HS256' }, 'oauth_failed'],
    ['wrong nonce', { nonce: 'not-the-nonce' }, 'oauth_state'],
    ['no nonce', { nonce: null }, 'oauth_state'],
    ['no email claim', { omitEmail: true }, 'oauth_failed'],
];

for (const [title, tampering, expected] of rejectedTokens) {
    test(`ID token with ${title} is rejected and creates nothing`, async () => {
        const res = await h.googleSignIn(identity('alex@example.com'), tampering as never);

        assert.equal(res.error, expected);
        assert.equal(res.accessToken, null);
        assert.equal(h.state.users.length, 0);
        assert.equal(h.state.identities.length, 0);
    });
}

test('the token request carries the PKCE verifier and the registered redirect URI', async () => {
    await h.googleSignIn(identity('alex@example.com'));

    const [request] = h.idp.tokenRequests;
    assert.ok((request!.codeVerifierSeen ?? '').length >= 43);
    assert.equal(request!.redirectUri, 'http://localhost:8000/api/user/google/callback');
});

test('the authorization URL asks for the code flow with state, nonce and an S256 challenge', async () => {
    const start = await h.call('GET', '/api/user/google/login');

    const params = new URL(start.location!).searchParams;
    assert.equal(params.get('response_type'), 'code');
    assert.equal(params.get('code_challenge_method'), 'S256');
    assert.equal(params.get('scope'), 'openid email profile');
    assert.ok(params.get('state') && params.get('nonce') && params.get('code_challenge'));
    assert.match(start.setCookie.join(';'), /google_oauth_state=.*HttpOnly/i);
});

test('a callback without the state cookie, or with a forged state, is rejected before any token exchange', async () => {
    const start = await h.call('GET', '/api/user/google/login');
    const { code } = h.idp.authorize(start.location!, identity('alex@example.com'));

    const noCookie = await h.call('GET', `/api/user/google/callback?code=${code}&state=forged`);
    const forged = await h.call('GET', `/api/user/google/callback?code=${code}&state=forged`, {
        cookie: start.setCookie.map((c) => c.split(';')[0]).join('; '),
    });

    assert.match(noCookie.location!, /error=oauth_state/);
    assert.match(forged.location!, /error=oauth_state/);
    assert.equal(h.idp.tokenRequests.length, 0);
});

test('a code cannot be replayed', async () => {
    const start = await h.call('GET', '/api/user/google/login');
    const cookie = start.setCookie.map((c) => c.split(';')[0]).join('; ');
    const { code, state } = h.idp.authorize(start.location!, identity('alex@example.com'));
    const url = `/api/user/google/callback?code=${code}&state=${encodeURIComponent(state)}`;

    const first = await h.call('GET', url, { cookie });
    const second = await h.call('GET', url, { cookie });

    assert.match(first.location!, /auth\/callback#/);
    assert.match(second.location!, /error=oauth_failed/);
});

test('cancelling at Google returns to the login page with access_denied', async () => {
    const res = await h.call('GET', '/api/user/google/callback?error=access_denied');

    assert.match(res.location!, /error=access_denied/);
});

test('a rotated Google signing key is picked up without a restart', async () => {
    await h.googleSignIn(identity('first@example.com'));
    h.idp.rotateKey();

    const res = await h.googleSignIn(identity('second@example.com'));

    assert.equal(res.error, null);
});

test('with the client secret unset Google sign-in fails closed and is not offered', async () => {
    const mutable = env as unknown as Record<string, unknown>;
    const secret = mutable.GOOGLE_CLIENT_SECRET;
    mutable.GOOGLE_CLIENT_SECRET = undefined;
    try {
        const start = await h.call('GET', '/api/user/google/login');
        const methods = await h.call('GET', '/api/v1/auth/methods');

        assert.match(start.location!, /error=google_unavailable/);
        assert.equal(start.setCookie.length, 0);
        assert.deepEqual(methods.body, {
            github: true,
            google: false,
            email_signup: true,
            methods: [{ id: 'github', label: 'GitHub', login_path: '/api/user/login' }],
        });
    } finally {
        mutable.GOOGLE_CLIENT_SECRET = secret;
    }
});

test('with the flag off Google sign-in is not offered even when configured', async () => {
    const mutable = env as unknown as Record<string, unknown>;
    mutable.GOOGLE_SIGNIN_ENABLED = false;
    try {
        const start = await h.call('GET', '/api/user/google/login');
        const methods = await h.call('GET', '/api/v1/auth/methods');

        assert.match(start.location!, /error=google_unavailable/);
        assert.equal(methods.body!.google, false);
    } finally {
        mutable.GOOGLE_SIGNIN_ENABLED = true;
    }
});
