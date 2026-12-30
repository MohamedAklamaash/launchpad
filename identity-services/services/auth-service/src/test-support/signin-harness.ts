import { mock } from 'node:test';
import { createServer, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { randomUUID } from 'node:crypto';
import {
    FAKE_GOOGLE_CLIENT_ID,
    FAKE_GOOGLE_CLIENT_SECRET,
    startFakeGoogleIdp,
} from './fake-google-idp';

const idp = await startFakeGoogleIdp();

process.env.NODE_ENV = 'test';
process.env.INTERNAL_API_TOKEN = 'i'.repeat(32);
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
process.env.FRONTEND_URL = 'http://frontend.test';
process.env.GITHUB_TOKEN = 'ghp_test';
process.env.GITHUB_CLIENT_ID = 'test';
process.env.GITHUB_CLIENT_SECRET = 'test';
process.env.REDIS_HOST = '127.0.0.1';
process.env.REDIS_PORT = '1';
process.env.REDIS_PASSWORD = 'test';
process.env.RABBITMQ_URL = 'amqp://guest:guest@127.0.0.1:1/';
process.env.ORGS_ENABLED = 'true';
process.env.EMAIL_SIGNUP_ENABLED ??= 'true';
process.env.GOOGLE_SIGNIN_ENABLED ??= 'true';
process.env.GOOGLE_CLIENT_ID ??= FAKE_GOOGLE_CLIENT_ID;
process.env.GOOGLE_CLIENT_SECRET ??= FAKE_GOOGLE_CLIENT_SECRET;
process.env.GOOGLE_DISCOVERY_URL = idp.discoveryUrl;
process.env.DEPLOY_ENV = 'test';

const Redis = (await import('ioredis')).default;
const { Op } = await import('sequelize');
const { sequelize } = await import('@/db/sequalize');
const db = await import('@/db');
const { createApp } = await import('@/app');
const { githubHttpClient } = await import('@/utils/http-client');
const queueModule = await import('@/messaging/producer/user-created.message');
const { installPersonalOrgStore } = await import('@/test-support/personal-org-store');
const { stubOutbox } = await import('@/test-support/outbox-stub');
const { EmailSignupService } = await import('@/service/invited-users/email-signup.service');
const { PasswordService } =
    await import('@/service/invited-users/invited-user.password.crud.service');
const { resetGoogleCaches } = await import('@/service/google/google-oidc.service');
const { verifyAccessToken } = await import('@/utils/handle-token');
const { accountIdForEmail } = await import('@/utils/account-id');

await stubOutbox();

export type Row = Record<string, unknown> & { id: string };
type Where = Record<string | symbol, unknown> & {
    logic?: unknown;
    attribute?: { constructor: { name: string } };
};

const lowerEmailWhere = (row: Row, where: Where): boolean =>
    String(row.email).toLowerCase() === where.logic;

const githubIdWhere = (row: Row, where: Where): boolean =>
    String((row.metadata as { github?: { id?: unknown } } | null)?.github?.id) === where.logic;

const matchesValue = (actual: unknown, expected: unknown): boolean => {
    if (expected === null || typeof expected !== 'object') return actual === expected;
    const spec = expected as Record<symbol, unknown>;
    if (spec[Op.in]) return (spec[Op.in] as unknown[]).includes(actual);
    if (spec[Op.ne] !== undefined) return actual !== spec[Op.ne];
    if (spec[Op.gt] !== undefined) return (actual as Date) > (spec[Op.gt] as Date);
    return actual === expected;
};

const matches = (row: Row, where: Where = {}): boolean => {
    if ('logic' in where && where.attribute) {
        return where.attribute.constructor.name === 'Cast'
            ? githubIdWhere(row, where)
            : lowerEmailWhere(row, where);
    }
    return Object.entries(where).every(([key, value]) => matchesValue(row[key], value));
};

export const createSigninHarness = async () => {
    const state = {
        users: [] as Row[],
        invitedUsers: [] as Row[],
        otps: [] as Row[],
        refreshTokens: [] as Row[],
        identities: [] as Row[],
        accounts: [] as Row[],
        jobs: [] as { name: string; data: Record<string, unknown> }[],
        registered: [] as Record<string, unknown>[],
        counters: new Map<string, number>(),
        redisDown: false,
    };

    const orgStore = await installPersonalOrgStore();

    const inFlight = new Set<Promise<unknown>>();
    const settle = async () => {
        while (inFlight.size > 0) await Promise.allSettled([...inFlight]);
    };
    const tracked = <T extends object>(proto: T, method: keyof T & string) => {
        const original = proto[method] as unknown as (...args: unknown[]) => Promise<unknown>;
        return mock.method(proto, method, function (this: unknown, ...args: unknown[]) {
            const run = original.apply(this, args);
            inFlight.add(run);
            run.finally(() => inFlight.delete(run)).catch(() => undefined);
            return run;
        } as never);
    };

    const rowOf = (table: Row[], attrs: Record<string, unknown>, defaults: Row): Row => {
        const row: Row = {
            ...defaults,
            ...attrs,
            id: (attrs.id as string) ?? randomUUID(),
        } as Row;
        Object.assign(row, {
            get: () =>
                Object.fromEntries(Object.entries(row).filter(([, v]) => typeof v !== 'function')),
            save: async () => row,
            changed: () => undefined,
            destroy: async () => {
                const at = table.indexOf(row);
                if (at >= 0) table.splice(at, 1);
            },
        });
        table.push(row);
        return row;
    };

    const finder = (table: () => Row[]) => async (o: { where?: Where }) =>
        table().find((r) => matches(r, o.where)) ?? null;

    const mocks = [
        tracked(EmailSignupService.prototype, 'requestSignup'),
        tracked(PasswordService.prototype, 'requestPasswordReset'),
        mock.method(sequelize, 'transaction', async (cb: (t: object) => Promise<unknown>) =>
            cb({ LOCK: { UPDATE: 'UPDATE', SHARE: 'SHARE' }, afterCommit: () => undefined }),
        ),
        mock.method(sequelize, 'query', async (sql: string, opts: { replacements?: Row }) => {
            const r = opts.replacements ?? ({} as Row);
            if (sql.includes('failed_otp_attempts = CASE')) {
                const row = state.invitedUsers.find(
                    (u) => String(u.email).toLowerCase() === (r.email as string),
                );
                if (!row) return [];
                row.failed_otp_attempts = ((row.failed_otp_attempts as number) ?? 0) + 1;
                return [{ ...row }];
            }
            if (sql.includes('SET is_authenticated = true')) {
                const row = state.invitedUsers.find((u) => u.id === r.userId)!;
                const firstVerification = !row.email_verified_at;
                row.is_authenticated = true;
                row.email_verified_at ??= new Date();
                if (firstVerification) {
                    row.password_hash = r.passwordHash;
                    if (r.markResetRequired) row.password_reset_required_at = new Date();
                }
                return [{ email_verified_at: row.email_verified_at }];
            }
            if (sql.includes('failed_otp_attempts = 0')) {
                const row = state.invitedUsers.find((u) => u.id === r.userId);
                if (row) row.failed_otp_attempts = 0;
            }
            return [];
        }),
        mock.method(Redis.prototype, 'eval', async (_s: string, _n: number, key: string) => {
            if (state.redisDown) throw new Error('redis unavailable');
            const next = (state.counters.get(key) ?? 0) + 1;
            state.counters.set(key, next);
            return next;
        }),
        mock.method(Redis.prototype, 'get', async (key: string) =>
            state.counters.has(key) ? String(state.counters.get(key)) : null,
        ),
        mock.method(Redis.prototype, 'ttl', async () => 900),
        mock.method(Redis.prototype, 'del', async (key: string) => state.counters.delete(key)),

        mock.method(
            db.User,
            'findOne',
            finder(() => state.users),
        ),
        mock.method(
            db.User,
            'findByPk',
            async (id: string) => state.users.find((u) => u.id === id) ?? null,
        ),
        mock.method(db.User, 'findAll', async (o: { where?: Where }) =>
            state.users.filter((u) => matches(u, o.where)),
        ),
        mock.method(db.User, 'create', async (attrs: Record<string, unknown>) =>
            rowOf(state.users, attrs, {
                account_id: null,
                infra_id: [],
                metadata: {},
                created_at: new Date(),
                updated_at: new Date(),
            } as unknown as Row),
        ),
        mock.method(db.User, 'update', async (values: Row, o: { where: Where }) => {
            state.users.filter((u) => matches(u, o.where)).forEach((u) => Object.assign(u, values));
            return [1];
        }),

        mock.method(
            db.InvitedUser,
            'findOne',
            finder(() => state.invitedUsers),
        ),
        mock.method(
            db.InvitedUser,
            'findByPk',
            async (id: string) => state.invitedUsers.find((u) => u.id === id) ?? null,
        ),
        mock.method(db.InvitedUser, 'findAll', async (o: { where?: Where }) =>
            state.invitedUsers.filter((u) => matches(u, o.where)),
        ),
        mock.method(db.InvitedUser, 'create', async (attrs: Record<string, unknown>) =>
            rowOf(state.invitedUsers, attrs, {
                account_id: null,
                email_verified_at: null,
                password_reset_required_at: null,
                signup_method: null,
                failed_otp_attempts: 0,
                forgot_password: false,
                roles: {},
                created_at: new Date(),
                updated_at: new Date(),
            } as unknown as Row),
        ),
        mock.method(db.InvitedUser, 'update', async (values: Row, o: { where: Where }) => {
            state.invitedUsers
                .filter((u) => matches(u, o.where))
                .forEach((u) => Object.assign(u, values));
            return [1];
        }),

        mock.method(db.UserOTP, 'create', async (attrs: Record<string, unknown>) =>
            rowOf(state.otps, attrs, {
                expires_at: new Date(Date.now() + 600_000),
            } as unknown as Row),
        ),
        mock.method(
            db.UserOTP,
            'findOne',
            finder(() => state.otps),
        ),
        mock.method(db.UserOTP, 'destroy', async (o: { where: Where }) => {
            const doomed = state.otps.filter((r) => matches(r, o.where));
            doomed.forEach((r) => state.otps.splice(state.otps.indexOf(r), 1));
            return doomed.length;
        }),

        mock.method(db.RefreshToken, 'create', async (attrs: Record<string, unknown>) =>
            rowOf(state.refreshTokens, attrs, {} as Row),
        ),
        mock.method(
            db.RefreshToken,
            'findOne',
            finder(() => state.refreshTokens),
        ),
        mock.method(db.RefreshToken, 'destroy', async (o: { where: Where }) => {
            const doomed = state.refreshTokens.filter((r) => matches(r, o.where));
            doomed.forEach((r) => state.refreshTokens.splice(state.refreshTokens.indexOf(r), 1));
            return doomed.length;
        }),
        mock.method(db.PasswordSettings, 'upsert', async () => [{}, true]),

        mock.method(db.AuthIdentity, 'create', async (attrs: Record<string, unknown>) =>
            rowOf(state.identities, attrs, {} as Row),
        ),
        mock.method(
            db.AuthIdentity,
            'findOne',
            finder(() => state.identities),
        ),

        mock.method(db.Account, 'findOrCreate', async (o: { where: Row; defaults: Row }) => {
            if (!state.accounts.some((a) => a.id === o.where.id)) state.accounts.push(o.defaults);
            return [o.defaults, true];
        }),
        mock.method(db.Membership, 'findAll', async () => []),

        mock.method(
            queueModule.userAuthenticationQueue,
            'add',
            async (name: string, data: Record<string, unknown>) => {
                state.jobs.push({ name, data });
                return undefined as never;
            },
        ),
        mock.method(queueModule.userCreatedPublisher, 'publish', (_key: string, body: Buffer) => {
            state.registered.push(
                (JSON.parse(body.toString()) as { payload: Record<string, unknown> }).payload,
            );
        }),
    ];

    const server: Server = createServer(createApp());
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
    const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;

    const call = async (
        method: string,
        path: string,
        opts: { body?: unknown; bearer?: string; ip?: string; cookie?: string } = {},
    ) => {
        const headers: Record<string, string> = {
            'content-type': 'application/json',
            'x-internal-token': process.env.INTERNAL_API_TOKEN as string,
        };
        if (opts.bearer) headers.authorization = `Bearer ${opts.bearer}`;
        if (opts.ip) headers['x-forwarded-for'] = opts.ip;
        if (opts.cookie) headers.cookie = opts.cookie;
        const res = await fetch(`${base}${path}`, {
            method,
            headers,
            redirect: 'manual',
            body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
        });
        const text = await res.text();
        let body: Record<string, unknown> | null = null;
        try {
            body = text ? (JSON.parse(text) as Record<string, unknown>) : null;
        } catch {
            body = null;
        }
        return {
            status: res.status,
            body,
            text,
            location: res.headers.get('location'),
            setCookie: res.headers.getSetCookie(),
        };
    };

    const callAnonymous = (method: string, path: string, body: unknown) =>
        fetch(`${base}${path}`, {
            method,
            headers: { 'content-type': 'application/json' },
            redirect: 'manual',
            body: JSON.stringify(body),
        });

    const waitForJobs = async (count: number, name?: string) => {
        await settle();
        for (let i = 0; i < 100; i++) {
            const found = state.jobs.filter((j) => !name || j.name === name);
            if (found.length >= count) return found;
            await new Promise((r) => setTimeout(r, 10));
        }
        return state.jobs.filter((j) => !name || j.name === name);
    };

    const claimsOf = (res: { body: Record<string, unknown> | null }) =>
        verifyAccessToken(res.body!.accessToken as string);

    const googleSignIn = async (
        identity: Parameters<typeof idp.authorize>[1],
        tampering?: Parameters<typeof idp.authorize>[2],
    ) => {
        const start = await call('GET', '/api/user/google/login');
        const cookie = start.setCookie.map((c) => c.split(';')[0]).join('; ');
        const { code, state: oauthState } = idp.authorize(start.location!, identity, tampering);
        const callback = await call(
            'GET',
            `/api/user/google/callback?code=${code}&state=${encodeURIComponent(oauthState)}`,
            { cookie },
        );
        const fragment = callback.location?.split('#')[1];
        const tokens = fragment ? new URLSearchParams(fragment) : null;
        return {
            ...callback,
            error: callback.location ? new URL(callback.location).searchParams.get('error') : null,
            accessToken: tokens?.get('access_token') ?? null,
            refreshToken: tokens?.get('refresh_token') ?? null,
        };
    };

    type GithubProfile = {
        id: number;
        login: string;
        email: string | null;
        emails: { email: string; primary: boolean; verified: boolean }[] | Error;
    };

    const withGithub = async <T>(profile: GithubProfile, run: () => Promise<T>): Promise<T> => {
        const post = mock.method(githubHttpClient, 'post', async () => ({
            data: { access_token: 'gh-token' },
        }));
        const get = mock.method(githubHttpClient, 'get', async (url: string) => {
            if (url.endsWith('/user/emails')) {
                if (profile.emails instanceof Error) throw profile.emails;
                return { data: profile.emails };
            }
            return {
                data: {
                    login: profile.login,
                    id: profile.id,
                    avatar_url: 'a',
                    email: profile.email,
                },
            };
        });
        try {
            return await run();
        } finally {
            post.mock.restore();
            get.mock.restore();
        }
    };

    const cookieOf = (res: { setCookie: string[] }) =>
        res.setCookie.map((c) => c.split(';')[0]).join('; ');

    const githubCallback = (profile: GithubProfile) =>
        withGithub(profile, async () => {
            const start = await call('GET', '/api/user/login');
            const cookie = cookieOf(start);
            const oauthState = new URL(start.location!).searchParams.get('state')!;
            const res = await call(
                'GET',
                `/api/user/callback?code=c&state=${encodeURIComponent(oauthState)}`,
                { cookie },
            );
            const fragment = res.location?.split('#')[1];
            return {
                ...res,
                error: res.location ? new URL(res.location).searchParams.get('error') : null,
                accessToken: fragment ? new URLSearchParams(fragment).get('access_token') : null,
            };
        });

    const githubLink = (bearer: string, profile: GithubProfile) =>
        withGithub(profile, async () => {
            const begin = await call('POST', '/api/user/github/link', { bearer });
            const ticketUrl = new URL((begin.body as { url: string }).url);
            const start = await call('GET', `${ticketUrl.pathname}${ticketUrl.search}`);
            const cookie = cookieOf(start);
            const oauthState = new URL(start.location!).searchParams.get('state')!;
            const res = await call(
                'GET',
                `/api/user/callback/link?code=c&state=${encodeURIComponent(oauthState)}`,
                { cookie },
            );
            const params = res.location ? new URL(res.location).searchParams : null;
            return {
                ...res,
                linked: params?.get('github') === 'linked',
                error: params?.get('github_error') ?? null,
            };
        });

    const reset = async () => {
        await settle();
        for (const rows of [
            state.users,
            state.invitedUsers,
            state.otps,
            state.refreshTokens,
            state.identities,
            state.accounts,
            state.jobs,
            state.registered,
            orgStore.memberships,
            orgStore.published,
        ]) {
            rows.length = 0;
        }
        orgStore.orgs.clear();
        state.counters.clear();
        state.redisDown = false;
        idp.tokenRequests.length = 0;
        resetGoogleCaches();
    };

    return {
        state,
        orgStore,
        idp,
        call,
        callAnonymous,
        waitForJobs,
        claimsOf,
        googleSignIn,
        githubCallback,
        githubLink,
        withGithub,
        cookieOf,
        reset,
        settle,
        accountIdForEmail,
        close: async () => {
            await new Promise<void>((resolve) => server.close(() => resolve()));
            await idp.close();
            mocks.forEach((m) => m.mock.restore());
        },
    };
};

export type SigninHarness = Awaited<ReturnType<typeof createSigninHarness>>;
