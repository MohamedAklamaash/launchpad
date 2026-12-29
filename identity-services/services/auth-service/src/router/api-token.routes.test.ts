import { test } from 'node:test';
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { createServer, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import type * as types from '@/service/api-tokens/api-token.types';

await import('@/test-support/org-invitation-harness');
const express = (await import('express')).default;
const { createApiTokenRouter } = await import('@/router/api-token.routes');
const { createApiTokenService } = await import('@/service/api-tokens/api-token.service');
const { hashTokenSecret } = await import('@/service/api-tokens/token-secret');
const { errorHandler } = await import('@/middleware/error.middleware');
const { signAccessToken } = await import('@/utils/handle-token');

type Row = types.TokenRecord;
type Credential = types.TokenCredential;

const NOW = new Date('2026-12-30T12:00:00Z');
const DAY = 24 * 60 * 60 * 1000;

const setup = async (options: { orgsEnabled?: boolean; enabled?: boolean } = {}) => {
    const rows: Row[] = [];
    const events: types.TokenEvent[] = [];
    const credentials = new Map<string, Credential>();
    const memberships = new Map<string, string>();
    const touches: string[] = [];
    const limiter = { allowed: true, retryAfterSeconds: 17 };
    let clock = NOW;

    const store: types.ApiTokenStore = {
        insert: async (row) => {
            const record = {
                id: randomUUID(),
                created_at: clock,
                last_used_at: null,
                last_used_ip: null,
                revoked_at: null,
                ...row,
            };
            rows.push(record);
            return record;
        },
        listForUser: async (userId) => rows.filter((r) => r.user_id === userId),
        findByHash: async (hash) => rows.find((r) => r.token_hash === hash) ?? null,
        findForUser: async (id, userId) =>
            rows.find((r) => r.id === id && r.user_id === userId) ?? null,
        countActive: async (userId, now) =>
            rows.filter((r) => r.user_id === userId && !r.revoked_at && r.expires_at > now).length,
        revoke: async (id, at) => {
            rows.find((r) => r.id === id)!.revoked_at = at;
        },
        touch: async (id, at, ip) => {
            touches.push(id);
            const row = rows.find((r) => r.id === id)!;
            row.last_used_at = at;
            row.last_used_ip = ip;
        },
        recordEvent: async (event) => {
            events.push(event);
        },
    };
    const directory: types.TokenDirectory = {
        credential: async (id) => credentials.get(id) ?? null,
        membershipRole: async (org, account) => memberships.get(`${org}:${account}`) ?? null,
        organizationNames: async (ids) => new Map(ids.map((id) => [id, 'Acme'])),
    };
    const service = createApiTokenService({
        store,
        directory,
        orgsEnabled: options.orgsEnabled ?? true,
        now: () => clock,
        limiter: {
            consume: async () => ({
                allowed: limiter.allowed,
                retryAfterSeconds: limiter.retryAfterSeconds,
            }),
        },
    });
    const app = express();
    app.use(express.json());
    app.use(
        '/api-tokens',
        createApiTokenRouter(service, { enabled: () => options.enabled ?? true }),
    );
    app.use(errorHandler);
    const server: Server = createServer(app);
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
    const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;

    const addUser = (role = 'developer') => {
        const id = randomUUID();
        const accountId = randomUUID();
        const orgId = randomUUID();
        credentials.set(id, {
            id,
            email: `${id.slice(0, 6)}@example.com`,
            user_name: 'Dev',
            role: 'user',
            account_id: accountId,
            email_verified_at: NOW,
        });
        memberships.set(`${orgId}:${accountId}`, role);
        const session = signAccessToken({
            sub: id,
            email: 'x@example.com',
            user_name: 'Dev',
            role: 'user',
            org_id: orgId,
            account_id: accountId,
        });
        return { id, accountId, orgId, session };
    };

    const call = async (
        method: string,
        path: string,
        opts: { bearer?: string; body?: unknown; headers?: Record<string, string> } = {},
    ) => {
        const response = await fetch(`${base}/api-tokens${path}`, {
            method,
            headers: {
                'content-type': 'application/json',
                ...(opts.bearer ? { authorization: `Bearer ${opts.bearer}` } : {}),
                ...opts.headers,
            },
            body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
        });
        const text = await response.text();
        return {
            status: response.status,
            headers: response.headers,
            text,
            body: text ? (JSON.parse(text) as Record<string, any>) : null,
        };
    };

    const introspect = (token: string, required = 'read', path = '/api/v1/applications/') =>
        call('POST', '/introspect', {
            body: {
                token,
                required_scope: required,
                method: 'GET',
                path,
                client_ip: '203.0.113.9',
            },
        });

    return {
        rows,
        events,
        credentials,
        memberships,
        touches,
        limiter,
        addUser,
        call,
        introspect,
        advance: (ms: number) => {
            clock = new Date(clock.getTime() + ms);
        },
        close: () => new Promise<void>((resolve) => server.close(() => resolve())),
    };
};

const mint = async (
    h: Awaited<ReturnType<typeof setup>>,
    user: ReturnType<Awaited<ReturnType<typeof setup>>['addUser']>,
    scope = 'read',
    extra = {},
) => {
    const res = await h.call('POST', '/', {
        bearer: user.session,
        body: { name: 'ci', scope, ...extra },
    });
    assert.equal(res.status, 201, res.text);
    return res.body as { id: string; token: string; expires_at: string };
};

test('create shows the secret once and stores only its hash', async () => {
    const h = await setup();
    try {
        const user = h.addUser();
        const created = await mint(h, user);

        assert.match(created.token, /^lpt_[A-Za-z0-9_-]{43}$/);
        assert.equal(h.rows.length, 1);
        assert.equal(h.rows[0]!.token_hash, hashTokenSecret(created.token));
        assert.ok(!JSON.stringify(h.rows).includes(created.token));
        assert.equal(new Date(created.expires_at).getTime() - NOW.getTime(), 90 * DAY);

        const listed = await h.call('GET', '/', { bearer: user.session });
        assert.equal(listed.status, 200);
        assert.ok(!listed.text.includes(created.token));
        assert.ok(!listed.text.includes('token_hash'));
        assert.equal(listed.body![0].org_name, 'Acme');
        assert.ok(!JSON.stringify(h.events).includes(created.token));
    } finally {
        await h.close();
    }
});

test('expiry defaults to 90 days, accepts up to 365 and refuses more', async () => {
    const h = await setup();
    try {
        const user = h.addUser();
        const year = await mint(h, user, 'read', { expires_in_days: 365 });
        assert.equal(new Date(year.expires_at).getTime() - NOW.getTime(), 365 * DAY);

        for (const bad of [366, 0, -1, 1.5]) {
            const res = await h.call('POST', '/', {
                bearer: user.session,
                body: { name: 'x', scope: 'read', expires_in_days: bad },
            });
            assert.equal(res.status, 422, String(bad));
        }
        const unknownScope = await h.call('POST', '/', {
            bearer: user.session,
            body: { name: 'x', scope: 'admin' },
        });
        assert.equal(unknownScope.status, 422);
    } finally {
        await h.close();
    }
});

test('an API token cannot create, list or revoke tokens', async () => {
    const h = await setup();
    try {
        const user = h.addUser();
        const created = await mint(h, user, 'deploy');

        const create = await h.call('POST', '/', {
            bearer: created.token,
            body: { name: 'child', scope: 'read' },
        });
        const list = await h.call('GET', '/', { bearer: created.token });
        const revoke = await h.call('DELETE', `/${created.id}`, { bearer: created.token });

        assert.deepEqual([create.status, list.status, revoke.status], [401, 401, 401]);
        assert.equal(h.rows.length, 1);
        assert.equal(h.rows[0]!.revoked_at, null);
    } finally {
        await h.close();
    }
});

test('token management without a session is refused', async () => {
    const h = await setup();
    try {
        assert.equal((await h.call('GET', '/')).status, 401);
        assert.equal(
            (await h.call('POST', '/', { body: { name: 'x', scope: 'read' } })).status,
            401,
        );
    } finally {
        await h.close();
    }
});

test('a read token passes read routes and is refused on deploy routes', async () => {
    const h = await setup();
    try {
        const user = h.addUser();
        const { token } = await mint(h, user, 'read');

        const read = await h.introspect(token, 'read');
        const deploy = await h.introspect(token, 'deploy', '/api/v1/applications/x/deploy/');

        assert.equal(read.status, 200);
        assert.equal(deploy.status, 403);
        assert.equal(deploy.body!.code, 'scope_insufficient');
        assert.equal(h.events.filter((e) => e.action === 'deploy_used').length, 0);
    } finally {
        await h.close();
    }
});

test('a deploy token passes both scopes and each deploy use is audited without the secret', async () => {
    const h = await setup();
    try {
        const user = h.addUser();
        const { token, id } = await mint(h, user, 'deploy');

        const read = await h.introspect(token, 'read');
        const deploy = await h.introspect(token, 'deploy', '/api/v1/applications/abc/deploy/?x=1');

        assert.equal(read.status, 200);
        assert.equal(deploy.status, 200);
        assert.deepEqual(deploy.body!.claims.api_token, { id, scope: 'deploy', name: 'ci' });
        assert.equal(deploy.body!.claims.org_id, user.orgId);
        assert.equal(deploy.body!.claims.account_id, user.accountId);
        const used = h.events.filter((e) => e.action === 'deploy_used');
        assert.equal(used.length, 1);
        assert.equal(used[0]!.path, '/api/v1/applications/abc/deploy/');
        assert.equal(used[0]!.ip, '203.0.113.9');
        assert.ok(!JSON.stringify(h.events).includes(token));
        assert.ok(!deploy.text.includes(token));
    } finally {
        await h.close();
    }
});

test('malformed, unknown, expired and revoked tokens are all 401 with distinct codes', async () => {
    const h = await setup();
    try {
        const user = h.addUser();
        const { token, id } = await mint(h, user, 'read', { expires_in_days: 1 });

        const malformed = await h.introspect('lpt_short');
        const unknown = await h.introspect(`lpt_${'A'.repeat(43)}`);
        assert.equal(malformed.body!.code, 'token_invalid');
        assert.equal(unknown.body!.code, 'token_invalid');

        assert.equal((await h.introspect(token)).status, 200);
        h.advance(2 * DAY);
        const expired = await h.introspect(token);
        assert.equal(expired.status, 401);
        assert.equal(expired.body!.code, 'token_expired');

        h.advance(-2 * DAY);
        const revoke = await h.call('DELETE', `/${id}`, { bearer: user.session });
        assert.equal(revoke.status, 204);
        const revoked = await h.introspect(token);
        assert.equal(revoked.status, 401);
        assert.equal(revoked.body!.code, 'token_revoked');
        assert.deepEqual(
            h.events.map((e) => e.action),
            ['created', 'revoked'],
        );
    } finally {
        await h.close();
    }
});

test('a token stops working when its owner is removed from the organization or deleted', async () => {
    const h = await setup();
    try {
        const user = h.addUser();
        const { token } = await mint(h, user, 'deploy');
        assert.equal((await h.introspect(token)).status, 200);

        h.memberships.delete(`${user.orgId}:${user.accountId}`);
        const removed = await h.introspect(token);
        assert.equal(removed.status, 401);
        assert.equal(removed.body!.code, 'membership_removed');

        h.memberships.set(`${user.orgId}:${user.accountId}`, 'viewer');
        assert.equal((await h.introspect(token)).status, 200);
        h.credentials.delete(user.id);
        assert.equal((await h.introspect(token)).status, 401);
    } finally {
        await h.close();
    }
});

test("one user cannot revoke another user's token", async () => {
    const h = await setup();
    try {
        const owner = h.addUser();
        const other = h.addUser();
        const { id, token } = await mint(h, owner);

        const res = await h.call('DELETE', `/${id}`, { bearer: other.session });

        assert.equal(res.status, 404);
        assert.equal((await h.introspect(token)).status, 200);
    } finally {
        await h.close();
    }
});

test('a token cannot be bound to an organization the creator is not in', async () => {
    const h = await setup();
    try {
        const user = h.addUser();
        const res = await h.call('POST', '/', {
            bearer: user.session,
            body: { name: 'x', scope: 'read', org_id: randomUUID() },
        });
        assert.equal(res.status, 404);
        assert.equal(h.rows.length, 0);
    } finally {
        await h.close();
    }
});

test('a rate limited token gets 429 with Retry-After', async () => {
    const h = await setup();
    try {
        const user = h.addUser();
        const { token } = await mint(h, user);
        h.limiter.allowed = false;

        const res = await h.introspect(token);

        assert.equal(res.status, 429);
        assert.equal(res.headers.get('retry-after'), '17');
        assert.equal(res.body!.code, 'rate_limited');
    } finally {
        await h.close();
    }
});

test('last used is written at most once a minute and records the client ip', async () => {
    const h = await setup();
    try {
        const user = h.addUser();
        const { token } = await mint(h, user);

        await h.introspect(token);
        await h.introspect(token);
        assert.equal(h.touches.length, 1);
        assert.equal(h.rows[0]!.last_used_ip, '203.0.113.9');

        h.advance(61_000);
        await h.introspect(token);
        assert.equal(h.touches.length, 2);
    } finally {
        await h.close();
    }
});

test('self describes the token, the user and the organization role', async () => {
    const h = await setup();
    try {
        const user = h.addUser('viewer');
        const { token } = await mint(h, user);

        const res = await h.call('GET', '/self', { bearer: token });

        assert.equal(res.status, 200);
        assert.equal(res.body!.organization.role, 'viewer');
        assert.equal(res.body!.organization.name, 'Acme');
        assert.equal(res.body!.token.scope, 'read');
        assert.ok(!res.text.includes(token));
        assert.equal((await h.call('GET', '/self', { bearer: user.session })).status, 401);
    } finally {
        await h.close();
    }
});

test('at most 20 active tokens per user', async () => {
    const h = await setup();
    try {
        const user = h.addUser();
        for (let i = 0; i < 20; i += 1) await mint(h, user);

        const res = await h.call('POST', '/', {
            bearer: user.session,
            body: { name: 'x', scope: 'read' },
        });

        assert.equal(res.status, 422);
        assert.equal(res.body!.code, 'too_many_tokens');
    } finally {
        await h.close();
    }
});

test('with the flag off every route is 404', async () => {
    const h = await setup({ enabled: false });
    try {
        const user = h.addUser();
        assert.equal((await h.call('GET', '/', { bearer: user.session })).status, 404);
        assert.equal((await h.introspect(`lpt_${'A'.repeat(43)}`)).status, 404);
    } finally {
        await h.close();
    }
});

test('with organizations off a token carries no org claims', async () => {
    const h = await setup({ orgsEnabled: false });
    try {
        const user = h.addUser();
        const { token } = await mint(h, user);

        const res = await h.introspect(token);

        assert.equal(res.status, 200);
        assert.equal(res.body!.claims.org_id, undefined);
        assert.equal(res.body!.claims.sub, user.id);
    } finally {
        await h.close();
    }
});
