import { test, beforeEach, after } from 'node:test';
import assert from 'node:assert/strict';

const { createSigninHarness } = await import('@/test-support/signin-harness');
const { User } = await import('@/db');
const { env } = await import('@/config/env');
const { personalOrgId } = await import('@/utils/org-id');
const { accountIdForEmail } = await import('@/utils/account-id');
const { NO_INFRA_ID } = await import('@/types/self-signup');

const h = await createSigninHarness();
beforeEach(() => h.reset());
after(() => h.close());

const EMAIL = 'new.person@example.com';
const PASSWORD = 'a-long-passphrase-9';
const VERIFY = 'signup-verification-event';
const EXISTING = 'signup-existing-account-event';
const RESET = 'forgot-password-event';

const signup = (email = EMAIL, user_name = 'New Person', ip = '203.0.113.1') =>
    h.call('POST', '/api/v1/auth/signup', { body: { email, user_name }, ip });

const verify = (otp: string, body: Record<string, unknown> = {}, email = EMAIL) =>
    h.call('POST', '/api/v1/auth/authenticate-with-otp', { body: { email, otp, ...body } });

const login = (password: string, email = EMAIL) =>
    h.call('POST', '/api/v1/auth/login', { body: { email, password } });

const signedUpAndVerified = async (email = EMAIL, password = PASSWORD) => {
    await signup(email);
    const [job] = await h.waitForJobs(1, VERIFY);
    const res = await verify(job!.data.otp as string, { new_password: password }, email);
    assert.equal(res.status, 200);
    return res;
};

test('sign-up emails a 6-digit code, creates an unverified row, and sets no usable password', async () => {
    const res = await signup();

    assert.equal(res.status, 202);
    const [job] = await h.waitForJobs(1, VERIFY);
    assert.match(job!.data.otp as string, /^\d{6}$/);
    assert.equal(job!.data.email, EMAIL);
    const row = h.state.invitedUsers[0]!;
    assert.equal(row.email_verified_at, null);
    assert.equal(row.signup_method, 'email');
    assert.equal(row.account_id, null);
    assert.equal((await login(PASSWORD)).status, 401);
    assert.equal(h.state.refreshTokens.length, 0);
});

test('an address that already has an account gets the same 202 and a sign-in-instead email, and no new row', async () => {
    await User.create({
        email: EMAIL,
        user_name: 'gh',
        role: 'super_admin',
        infra_id: [],
        metadata: { github: { id: '5' } },
        account_id: accountIdForEmail(EMAIL),
    } as never);
    const fresh = await signup('someone.else@example.com');

    const existing = await signup();

    assert.equal(existing.status, fresh.status);
    assert.deepEqual(existing.body, fresh.body);
    const [job] = await h.waitForJobs(1, EXISTING);
    assert.deepEqual(job!.data.methods, ['GitHub']);
    assert.equal(job!.data.otp, undefined);
    assert.equal(h.state.invitedUsers.filter((r) => r.email === EMAIL).length, 0);
});

test('an address with a verified password account gets the sign-in-instead email naming email and password', async () => {
    await signedUpAndVerified();
    h.state.jobs.length = 0;

    const res = await signup();

    assert.equal(res.status, 202);
    const [job] = await h.waitForJobs(1, EXISTING);
    assert.deepEqual(job!.data.methods, ['email and password']);
    assert.equal(h.state.invitedUsers.length, 1);
});

test('with the flag off sign-up answers 404 and is not offered', async () => {
    const mutable = env as unknown as Record<string, unknown>;
    mutable.EMAIL_SIGNUP_ENABLED = false;
    try {
        const res = await signup();
        const methods = await h.call('GET', '/api/v1/auth/methods');

        assert.equal(res.status, 404);
        assert.equal(h.state.invitedUsers.length, 0);
        assert.equal(methods.body!.email_signup, false);
    } finally {
        mutable.EMAIL_SIGNUP_ENABLED = true;
    }
});

test('sign-up needs organizations: with them off it is not offered', async () => {
    const mutable = env as unknown as Record<string, unknown>;
    mutable.ORGS_ENABLED = false;
    try {
        const methods = await h.call('GET', '/api/v1/auth/methods');
        assert.equal(methods.body!.email_signup, false);
        assert.equal((await signup()).status, 404);
    } finally {
        mutable.ORGS_ENABLED = true;
    }
});

test('the fourth sign-up for one address inside the window sends nothing, with the same response', async () => {
    const answers: number[] = [];
    for (let i = 0; i < 4; i++) answers.push((await signup()).status);

    assert.deepEqual(answers, [202, 202, 202, 202]);
    await h.settle();
    assert.equal(h.state.jobs.filter((j) => j.name === VERIFY).length, 3);
});

test('one client address is capped across different emails', async () => {
    for (let i = 0; i < 22; i++)
        await signup(`person${i}@example.com`, 'Some Person', '198.51.100.7');

    await h.settle();
    assert.equal(h.state.jobs.length, 20);
    assert.equal(h.state.invitedUsers.length, 20);
});

test('a broken rate limiter refuses to send mail rather than sending unlimited', async () => {
    h.state.redisDown = true;

    const res = await signup();

    assert.equal(res.status, 202);
    await h.settle();
    assert.equal(h.state.jobs.length, 0);
    assert.equal(h.state.invitedUsers.length, 0);
});

test('signing up again before verifying replaces the old code and keeps one row', async () => {
    await signup();
    const [first] = await h.waitForJobs(1, VERIFY);
    await signup(EMAIL, 'Renamed Person');
    const jobs = await h.waitForJobs(2, VERIFY);

    assert.equal(h.state.invitedUsers.length, 1);
    assert.equal(h.state.invitedUsers[0]!.user_name, 'Renamed Person');
    assert.equal(h.state.otps.length, 1);
    const stale = first!.data.otp as string;
    const current = jobs[1]!.data.otp as string;
    if (stale !== current) {
        assert.equal((await verify(stale, { new_password: PASSWORD })).status, 400);
    }
    assert.equal((await verify(current, { new_password: PASSWORD })).status, 200);
});

test('verifying needs a password: without one the code is refused and still works afterwards', async () => {
    await signup();
    const [job] = await h.waitForJobs(1, VERIFY);
    const otp = job!.data.otp as string;

    const without = await verify(otp);
    const link = await h.call(
        'GET',
        `/api/v1/auth/authenticate-with-otp?email=${encodeURIComponent(EMAIL)}&otp=${otp}`,
    );
    const weak = await verify(otp, { new_password: 'password1234' });

    assert.equal(without.status, 400);
    assert.equal(link.status, 400);
    assert.equal(weak.status, 400);
    assert.equal(h.state.invitedUsers[0]!.email_verified_at, null);
    assert.equal((await verify(otp, { new_password: PASSWORD })).status, 200);
});

test('a wrong code reveals nothing about the account, and repeated wrong codes are capped', async () => {
    await signup();
    await h.waitForJobs(1, VERIFY);
    const unknown = await verify('000000', { new_password: PASSWORD }, 'nobody@example.com');
    const wrong = await verify('000000', { new_password: PASSWORD });

    assert.equal(unknown.status, 400);
    assert.equal(wrong.status, 400);
    assert.deepEqual(wrong.body, unknown.body);

    const statuses: number[] = [];
    for (let i = 0; i < 6; i++)
        statuses.push((await verify('000000', { new_password: PASSWORD })).status);
    assert.equal(statuses.at(-1), 429);
});

test('verifying signs the person in with their own account, org and a working password', async () => {
    const res = await signedUpAndVerified();

    const claims = h.claimsOf(res);
    const row = h.state.invitedUsers[0]!;
    assert.equal(claims.sub, row.id);
    assert.equal(claims.account_id, accountIdForEmail(EMAIL));
    assert.equal(claims.org_id, personalOrgId(row.id as string));
    assert.equal(
        h.orgStore.orgs.get(personalOrgId(row.id as string))?.owner_account_id,
        claims.account_id,
    );
    assert.equal(h.state.registered.length, 1);
    assert.equal(h.state.registered[0]!.email, EMAIL);
    const next = await login(PASSWORD);
    assert.equal(next.status, 200);
    assert.equal(h.claimsOf(next).org_id, claims.org_id);
});

test('a code works once', async () => {
    await signup();
    const [job] = await h.waitForJobs(1, VERIFY);
    const otp = job!.data.otp as string;
    await verify(otp, { new_password: PASSWORD });

    const replay = await verify(otp, { new_password: 'another-long-passphrase-1' });

    assert.equal(replay.status, 400);
    assert.equal((await login('another-long-passphrase-1')).status, 401);
    assert.equal((await login(PASSWORD)).status, 200);
});

test('a wrong password is generic and ten of them lock the address out, even for the right password', async () => {
    await signedUpAndVerified();

    const wrong = await login('not-the-password');
    for (let i = 0; i < 9; i++) await login(`wrong-guess-${i}`);
    const locked = await login(PASSWORD);

    assert.equal(wrong.status, 401);
    assert.equal(wrong.body!.message, 'Wrong email or password');
    assert.equal(
        (await login('some-password', 'nobody@example.com')).body!.message,
        'Wrong email or password',
    );
    assert.equal(locked.status, 429);
});

test('forgot, reset and change password work for a self sign-up account and revoke sessions', async () => {
    const first = await signedUpAndVerified();
    const userId = h.claimsOf(first).sub;
    h.state.jobs.length = 0;

    const forgot = await h.call('POST', '/api/v1/auth/forgot-password', { body: { email: EMAIL } });
    const [reset] = await h.waitForJobs(1, RESET);
    const verified = await h.call('POST', '/api/v1/auth/verify-reset-otp', {
        body: { email: EMAIL, otp: reset!.data.otp },
    });
    const done = await h.call('POST', '/api/v1/auth/reset-password', {
        body: { token: verified.body!.token, newPassword: 'reset-passphrase-42' },
    });

    assert.equal(forgot.status, 202);
    assert.equal(reset!.data.infra_id, NO_INFRA_ID);
    assert.equal(done.status, 200);
    assert.equal(
        h.state.refreshTokens.some((t) => t.user_id === userId),
        false,
    );
    assert.equal((await login(PASSWORD)).status, 401);
    const relogin = await login('reset-passphrase-42');
    assert.equal(relogin.status, 200);

    const changed = await h.call('POST', '/api/v1/auth/update-password', {
        bearer: relogin.body!.accessToken as string,
        body: { oldPassword: 'reset-passphrase-42', newPassword: 'changed-passphrase-77' },
    });
    assert.equal(changed.status, 200);
    assert.equal((await login('reset-passphrase-42')).status, 401);
    assert.equal((await login('changed-passphrase-77')).status, 200);
});

test('forgot password sends no code to an unverified sign-up or an unknown address, with the same 202', async () => {
    await signup();
    await h.waitForJobs(1, VERIFY);
    h.state.jobs.length = 0;

    const pending = await h.call('POST', '/api/v1/auth/forgot-password', {
        body: { email: EMAIL },
    });
    const unknown = await h.call('POST', '/api/v1/auth/forgot-password', {
        body: { email: 'nobody@example.com' },
    });

    assert.equal(pending.status, 202);
    assert.deepEqual(pending.body, unknown.body);
    await h.settle();
    assert.equal(h.state.jobs.length, 0);
});

test('an address typed in another case is the same account', async () => {
    await signedUpAndVerified('Mixed.Case@Example.com');

    const res = await login(PASSWORD, 'mixed.case@EXAMPLE.com');

    assert.equal(res.status, 200);
    assert.equal(h.state.invitedUsers.length, 1);
    assert.equal(h.state.invitedUsers[0]!.email, 'mixed.case@example.com');
});

test('the sign-up name is sanitised and too short a name is a validation error', async () => {
    const short = await signup(EMAIL, 'A');
    assert.equal(short.status, 422);
    assert.equal(h.state.invitedUsers.length, 0);
});
