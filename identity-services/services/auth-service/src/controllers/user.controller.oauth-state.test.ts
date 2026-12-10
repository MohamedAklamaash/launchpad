import { test, mock } from 'node:test';
import assert from 'node:assert/strict';
import type { Request, Response } from 'express';

// env.ts validates process.env at import time via zod — every required field needs a
// value before the first (dynamic) import of anything that pulls it in, since these are
// test-only dummy values, never real secrets.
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
process.env.GITHUB_CLIENT_ID = 'test-client-id';
process.env.GITHUB_CLIENT_SECRET = 'test';
process.env.REDIS_HOST = '127.0.0.1';
process.env.REDIS_PORT = '1';
process.env.REDIS_PASSWORD = 'test';
process.env.RABBITMQ_URL = 'amqp://guest:guest@127.0.0.1:1/';

// Importing the controller pulls in UserFacadeService, whose methods we mock below rather
// than exercise for real (no GitHub, no DB).
const { LoginWithGitHub, GitHubCallback } = await import('@/controllers/user.controller');
const { UserFacadeService } = await import('@/service/user.facade.service');
const { OAUTH_STATE_COOKIE, HOST_OAUTH_STATE_COOKIE, generateOAuthState } =
    await import('@/utils/oauth-state');
const { githubHttpClient } = await import('@/utils/http-client');

type Jar = { value?: string };

const fakeRequest = (query: Record<string, string>, jar: Jar) =>
    ({
        query,
        secure: false,
        headers: {
            cookie: jar.value
                ? `${OAUTH_STATE_COOKIE}=${encodeURIComponent(jar.value)}`
                : undefined,
        },
    }) as unknown as Request;

const fakeResponse = (jar: Jar) => {
    let statusCode: number | undefined;
    let jsonBody: unknown;
    let redirectUrl: string | undefined;
    const res = {
        cookie(name: string, value: string) {
            if (name === OAUTH_STATE_COOKIE) jar.value = value;
            return res;
        },
        clearCookie(name: string) {
            if (name === OAUTH_STATE_COOKIE) jar.value = undefined;
            return res;
        },
        status(code: number) {
            statusCode = code;
            return res;
        },
        json(body: unknown) {
            jsonBody = body;
            return res;
        },
        redirect(url: string) {
            redirectUrl = url;
            return res;
        },
    } as unknown as Response;
    return {
        res,
        getStatus: () => statusCode,
        getJson: () => jsonBody,
        getRedirect: () => redirectUrl,
    };
};

const stateFromRedirectUrl = (url: string) => new URL(url).searchParams.get('state');

test('the GitHub authorize URL includes a state bound to a cookie on the same response', async () => {
    const jar: Jar = {};
    const { res, getRedirect } = fakeResponse(jar);
    await LoginWithGitHub(fakeRequest({}, jar), res);

    const redirectUrl = getRedirect();
    assert.ok(redirectUrl?.startsWith('https://github.com/login/oauth/authorize?'));
    const state = stateFromRedirectUrl(redirectUrl!);
    assert.ok(state && state.length > 0);
    assert.equal(
        jar.value,
        state,
        'the state cookie must carry the same value as the authorize URL',
    );
});

test('callback with no state and no cookie at all is rejected before any token exchange', async () => {
    const exchangeSpy = mock.method(githubHttpClient, 'post', async () => {
        throw new Error('token exchange should not have been called');
    });
    try {
        const jar: Jar = {};
        const { res, getRedirect } = fakeResponse(jar);
        await GitHubCallback(fakeRequest({ code: 'some-code' }, jar), res);

        assert.ok(getRedirect()?.endsWith('/login?error=oauth_state'));
        assert.equal(exchangeSpy.mock.callCount(), 0);
    } finally {
        exchangeSpy.mock.restore();
    }
});

test('callback with a valid state cookie but no state query param (attacker link omits it) is rejected before any token exchange', async () => {
    const exchangeSpy = mock.method(githubHttpClient, 'post', async () => {
        throw new Error('token exchange should not have been called');
    });
    try {
        // Simulates the realistic login-CSRF attempt: the victim has a fresh, legitimate
        // state cookie from their own /login, but the attacker's crafted callback link
        // carries no state (or someone else's), since the attacker never gets that cookie.
        const jar: Jar = { value: generateOAuthState() };
        const { res, getRedirect } = fakeResponse(jar);
        await GitHubCallback(fakeRequest({ code: 'attacker-code' }, jar), res);

        assert.ok(getRedirect()?.endsWith('/login?error=oauth_state'));
        assert.equal(exchangeSpy.mock.callCount(), 0);
    } finally {
        exchangeSpy.mock.restore();
    }
});

test('callback whose state does not match the cookie is rejected before any token exchange', async () => {
    const exchangeSpy = mock.method(githubHttpClient, 'post', async () => {
        throw new Error('token exchange should not have been called');
    });
    try {
        const jar: Jar = { value: generateOAuthState() };
        const { res, getRedirect, getJson } = fakeResponse(jar);
        await GitHubCallback(
            fakeRequest({ code: 'some-code', state: generateOAuthState() }, jar),
            res,
        );

        assert.ok(getRedirect()?.endsWith('/login?error=oauth_state'));
        assert.equal(getJson(), undefined, 'no JSON body: the browser is sent back to /login');
        assert.equal(exchangeSpy.mock.callCount(), 0);
    } finally {
        exchangeSpy.mock.restore();
    }
});

test('callback with an expired state is rejected before any token exchange', async () => {
    const exchangeSpy = mock.method(githubHttpClient, 'post', async () => {
        throw new Error('token exchange should not have been called');
    });
    const elevenMinutesAgo = Date.now() - 11 * 60 * 1000;
    const nowSpy = mock.method(Date, 'now', () => elevenMinutesAgo);
    const expiredState = generateOAuthState();
    nowSpy.mock.restore();

    try {
        const jar: Jar = { value: expiredState };
        const { res, getRedirect } = fakeResponse(jar);
        await GitHubCallback(fakeRequest({ code: 'some-code', state: expiredState }, jar), res);

        assert.ok(getRedirect()?.endsWith('/login?error=oauth_state'));
        assert.equal(exchangeSpy.mock.callCount(), 0);
    } finally {
        exchangeSpy.mock.restore();
    }
});

test('a state cannot be replayed after its first (successful) use', async () => {
    const handleCallbackSpy = mock.method(
        UserFacadeService.prototype,
        'handleCallback',
        async () => ({
            token: 'gh-token',
            username: 'octocat',
            github_id: '1',
            avatar_url: 'https://example.com/a.png',
            email: 'octocat@example.com',
        }),
    );
    const upsertUserSpy = mock.method(UserFacadeService.prototype, 'upsertUser', async () => ({
        accessToken: 'access-1',
        refreshToken: 'refresh-1',
    }));

    try {
        const jar: Jar = {};
        const loginRes = fakeResponse(jar);
        await LoginWithGitHub(fakeRequest({}, jar), loginRes.res);
        const state = stateFromRedirectUrl(loginRes.getRedirect()!)!;

        const first = fakeResponse(jar);
        await GitHubCallback(fakeRequest({ code: 'valid-code', state }, jar), first.res);
        assert.equal(first.getStatus(), undefined, 'first use should not be rejected');
        assert.equal(handleCallbackSpy.mock.callCount(), 1);
        const redirectUrl = first.getRedirect();
        assert.ok(redirectUrl?.includes('#access_token=access-1&refresh_token=refresh-1'));
        assert.ok(
            !redirectUrl?.includes('?access_token='),
            'tokens must not be in the query string',
        );
        assert.equal(jar.value, undefined, 'the cookie must be cleared after first use');

        const replay = fakeResponse(jar);
        await GitHubCallback(fakeRequest({ code: 'valid-code', state }, jar), replay.res);
        assert.ok(replay.getRedirect()?.endsWith('/login?error=oauth_state'));
        assert.equal(
            handleCallbackSpy.mock.callCount(),
            1,
            'a replayed state must not trigger a second exchange',
        );
    } finally {
        handleCallbackSpy.mock.restore();
        upsertUserSpy.mock.restore();
    }
});

test('a valid, matching, unexpired state proceeds to token exchange', async () => {
    const handleCallbackSpy = mock.method(
        UserFacadeService.prototype,
        'handleCallback',
        async () => ({
            token: 'gh-token',
            username: 'octocat',
            github_id: '1',
            avatar_url: 'https://example.com/a.png',
            email: 'octocat@example.com',
        }),
    );
    const upsertUserSpy = mock.method(UserFacadeService.prototype, 'upsertUser', async () => ({
        accessToken: 'access-2',
        refreshToken: 'refresh-2',
    }));

    try {
        const jar: Jar = {};
        const loginRes = fakeResponse(jar);
        await LoginWithGitHub(fakeRequest({}, jar), loginRes.res);
        const state = stateFromRedirectUrl(loginRes.getRedirect()!)!;

        const callbackRes = fakeResponse(jar);
        await GitHubCallback(fakeRequest({ code: 'valid-code', state }, jar), callbackRes.res);

        assert.equal(handleCallbackSpy.mock.callCount(), 1);
        assert.equal(upsertUserSpy.mock.callCount(), 1);
        assert.equal(callbackRes.getStatus(), undefined);
        assert.ok(callbackRes.getRedirect()?.startsWith('http://localhost:3000/auth/callback#'));
    } finally {
        handleCallbackSpy.mock.restore();
        upsertUserSpy.mock.restore();
    }
});

type CookieCall = { name: string; options: Record<string, unknown> };

const cookieRecorder = () => {
    const calls: CookieCall[] = [];
    const res = {
        cookie(name: string, _value: string, options: Record<string, unknown>) {
            calls.push({ name, options });
            return res;
        },
        redirect() {
            return res;
        },
    } as unknown as Response;
    return { res, calls };
};

test('over https the state cookie is __Host- prefixed, Secure, Path=/ with no Domain', async () => {
    const { res, calls } = cookieRecorder();
    const req = { query: {}, secure: true, headers: {} } as unknown as Request;
    await LoginWithGitHub(req, res);

    assert.equal(calls.length, 1);
    assert.equal(calls[0].name, HOST_OAUTH_STATE_COOKIE);
    assert.equal(calls[0].name, '__Host-gh_oauth_state');
    assert.equal(calls[0].options.secure, true);
    assert.equal(calls[0].options.path, '/');
    assert.equal('domain' in calls[0].options, false);
});

test('behind a TLS-terminating proxy the __Host- name is used too', async () => {
    const { res, calls } = cookieRecorder();
    const req = {
        query: {},
        secure: false,
        headers: { 'x-forwarded-proto': 'https' },
    } as unknown as Request;
    await LoginWithGitHub(req, res);

    assert.equal(calls[0].name, HOST_OAUTH_STATE_COOKIE);
});

test('over plain http the legacy cookie name is kept so local dev still works', async () => {
    const { res, calls } = cookieRecorder();
    const req = { query: {}, secure: false, headers: {} } as unknown as Request;
    await LoginWithGitHub(req, res);

    assert.equal(calls[0].name, OAUTH_STATE_COOKIE);
    assert.equal(calls[0].options.secure, false);
});

test('callback accepts the state from either cookie name during the transition', async () => {
    for (const name of [HOST_OAUTH_STATE_COOKIE, OAUTH_STATE_COOKIE]) {
        const handleCallbackSpy = mock.method(
            UserFacadeService.prototype,
            'handleCallback',
            async () => ({
                token: 'gh-token',
                username: 'octocat',
                github_id: '1',
                avatar_url: 'https://example.com/a.png',
                email: 'octocat@example.com',
            }),
        );
        const upsertUserSpy = mock.method(UserFacadeService.prototype, 'upsertUser', async () => ({
            accessToken: 'access-1',
            refreshToken: 'refresh-1',
        }));
        try {
            const state = generateOAuthState();
            const req = {
                query: { code: 'c', state },
                secure: false,
                headers: { cookie: `${name}=${encodeURIComponent(state)}` },
            } as unknown as Request;
            const { res, getRedirect } = fakeResponse({});
            await GitHubCallback(req, res);

            assert.ok(
                !getRedirect()?.includes('error=oauth_state'),
                `cookie ${name} should be accepted`,
            );
            assert.equal(handleCallbackSpy.mock.callCount(), 1);
        } finally {
            handleCallbackSpy.mock.restore();
            upsertUserSpy.mock.restore();
        }
    }
});

const validStateFlow = async () => {
    const jar: Jar = {};
    const loginRes = fakeResponse(jar);
    await LoginWithGitHub(fakeRequest({}, jar), loginRes.res);
    return { jar, state: stateFromRedirectUrl(loginRes.getRedirect()!)! };
};

test('B5: every callback failure redirects to /login with a fixed code, never JSON or raw text', async () => {
    const { HttpError } = await import('@launchpad/common');

    // Cancel on GitHub's consent screen.
    let { jar, state } = await validStateFlow();
    let r = fakeResponse(jar);
    await GitHubCallback(fakeRequest({ error: 'access_denied', state }, jar), r.res);
    assert.equal(r.getRedirect(), 'http://localhost:3000/login?error=access_denied');

    // Valid state but no code.
    ({ jar, state } = await validStateFlow());
    r = fakeResponse(jar);
    await GitHubCallback(fakeRequest({ state }, jar), r.res);
    assert.equal(r.getRedirect(), 'http://localhost:3000/login?error=oauth_missing_code');

    // Token exchange throws something with internal detail in its message.
    const leaky = mock.method(UserFacadeService.prototype, 'handleCallback', async () => {
        throw new Error('connect ECONNREFUSED 10.0.0.5:443 secret-ish detail');
    });
    try {
        ({ jar, state } = await validStateFlow());
        r = fakeResponse(jar);
        await GitHubCallback(fakeRequest({ code: 'c', state }, jar), r.res);
        assert.equal(r.getRedirect(), 'http://localhost:3000/login?error=oauth_failed');
        assert.equal(r.getStatus(), undefined);
    } finally {
        leaky.mock.restore();
    }

    // The account-link conflict keeps a specific code the login page explains.
    const conflict = mock.method(UserFacadeService.prototype, 'handleCallback', async () => {
        throw new HttpError(409, 'This email is already linked to a different GitHub account.');
    });
    try {
        ({ jar, state } = await validStateFlow());
        r = fakeResponse(jar);
        await GitHubCallback(fakeRequest({ code: 'c', state }, jar), r.res);
        assert.equal(r.getRedirect(), 'http://localhost:3000/login?error=account_conflict');
    } finally {
        conflict.mock.restore();
    }
});
