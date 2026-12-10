import { test, mock, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';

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
process.env.JWT_REFRESH_EXPIRES_IN = '30d';
process.env.GATEWAY_URL = 'http://localhost:8000';
process.env.GITHUB_TOKEN = 'ghp_test';
process.env.GITHUB_CLIENT_ID = 'test';
process.env.GITHUB_CLIENT_SECRET = 'test';
process.env.REDIS_HOST = '127.0.0.1';
process.env.REDIS_PORT = '1';
process.env.REDIS_PASSWORD = 'test';
process.env.RABBITMQ_URL = 'amqp://guest:guest@127.0.0.1:1/';
process.env.ORGS_ENABLED = 'true';

const jwt = (await import('jsonwebtoken')).default;
const { Op } = await import('sequelize');
const { sequelize } = await import('@/db/sequalize');
const { InvitedUser, Membership, RefreshToken, User } = await import('@/db');
const { InvitedUserAuthService } =
    await import('@/service/invited-users/invited-user.auth.service');
const { SwitchOrgService } = await import('@/service/organizations/switch-org.service');
const { revokeRefreshTokens } = await import('@/service/organizations/member-access-revocation');
const { signAccessToken, signRefreshToken, verifyAccessToken, verifyRefreshToken } =
    await import('@/utils/handle-token');
const { HttpError } = await import('@launchpad/common');

const USER_ID = '019f2c2b-9b19-71a9-8f3e-cd81d13e0101';
const ACCOUNT_ID = '9762168d-fbdc-5ee1-aa27-39ad30b60101';
const TEAM_ORG = '019f2c2b-9b19-71a9-8f3e-cd81d13e0abd';

const user = {
    id: USER_ID,
    email: 'member@example.com',
    user_name: 'member',
    role: 'super_admin',
    infra_id: [],
    account_id: ACCOUNT_ID,
    email_verified_at: new Date('2026-01-01T00:00:00Z'),
    created_at: new Date('2026-01-01T00:00:00Z'),
};

type Row = { token_id: string; user_id: string; active_org_id: string | null };

// An in-memory refresh_tokens table: the service code under test runs unmodified; only the
// database edge is replaced, and it keeps state across calls so revocation is observable.
const rows = new Map<string, Row>();
let memberships = new Set<string>();
const spies: { mock: { restore: () => void } }[] = [];

const userIdsIn = (where: { user_id: unknown }): string[] => {
    const value = where.user_id as string | Record<symbol, string[]>;
    return typeof value === 'string' ? [value] : value[Op.in];
};

beforeEach(() => {
    rows.clear();
    memberships = new Set([TEAM_ORG]);
    spies.push(
        mock.method(sequelize, 'transaction', async (cb: (t: object) => unknown) =>
            cb({ LOCK: { UPDATE: 'UPDATE' }, afterCommit: () => undefined }),
        ),
        mock.method(RefreshToken, 'create', async (attrs: Row) => {
            rows.set(attrs.token_id, { ...attrs });
            return { ...attrs };
        }),
        mock.method(RefreshToken, 'findOne', async ({ where }: { where: Row }) => {
            const row = rows.get(where.token_id);
            if (!row || row.user_id !== where.user_id) return null;
            return { ...row, destroy: async () => void rows.delete(row.token_id) };
        }),
        mock.method(RefreshToken, 'destroy', async ({ where }: { where: { user_id: unknown } }) => {
            const ids = userIdsIn(where);
            for (const [id, row] of rows) if (ids.includes(row.user_id)) rows.delete(id);
        }),
        mock.method(InvitedUser, 'findByPk', async () => null),
        mock.method(InvitedUser, 'findAll', async () => []),
        mock.method(InvitedUser, 'findOne', async () => null),
        mock.method(User, 'findByPk', async () => user),
        mock.method(User, 'findOne', async () => user),
        mock.method(User, 'findAll', async ({ where }: { where: { account_id: string } }) =>
            where.account_id === ACCOUNT_ID ? [user] : [],
        ),
        mock.method(
            Membership,
            'findOne',
            async ({ where }: { where: { organization_id: string } }) =>
                memberships.has(where.organization_id) ? { id: 'm1', role: 'developer' } : null,
        ),
    );
});

afterEach(() => {
    while (spies.length) spies.pop()!.mock.restore();
});

const service = new InvitedUserAuthService();

const seedSession = (activeOrg = TEAM_ORG) => {
    const tokenId = crypto.randomUUID();
    rows.set(tokenId, { token_id: tokenId, user_id: USER_ID, active_org_id: activeOrg });
    return signRefreshToken({ sub: USER_ID, tokenId, auth_time: Math.floor(Date.now() / 1000) });
};

const rejects401 = (promise: Promise<unknown>) =>
    assert.rejects(promise, (e: unknown) => e instanceof HttpError && e.statusCode === 401);

test('an expired access token is rejected with 401', () => {
    const expired = signAccessToken(
        { sub: USER_ID, email: user.email, user_name: user.user_name, role: user.role },
        '-1s',
    );
    assert.throws(
        () => verifyAccessToken(expired),
        (e: unknown) => e instanceof HttpError && e.statusCode === 401,
    );
});

test('an access token lives exactly JWT_EXPIRES_IN', () => {
    const token = signAccessToken({
        sub: USER_ID,
        email: user.email,
        user_name: user.user_name,
        role: user.role,
    });
    const { iat, exp } = jwt.decode(token) as { iat: number; exp: number };
    assert.equal(exp - iat, 15 * 60);
});

test('an expired refresh token is rejected before the session store is touched', async () => {
    const tokenId = crypto.randomUUID();
    rows.set(tokenId, { token_id: tokenId, user_id: USER_ID, active_org_id: TEAM_ORG });
    const expired = jwt.sign(
        { sub: USER_ID, tokenId, exp: Math.floor(Date.now() / 1000) - 1 },
        process.env.JWT_REFRESH_SECRET!,
    );
    await rejects401(service.refresh(expired));
    assert.ok(rows.has(tokenId), 'an expired token must not rotate or delete the stored session');
});

for (const [label, forge] of [
    ['signed with the access secret', (p: object) => jwt.sign(p, process.env.JWT_SECRET!)],
    ['signed with an unrelated secret', (p: object) => jwt.sign(p, 'z'.repeat(32))],
    ['unsigned (alg none)', (p: object) => jwt.sign(p, '', { algorithm: 'none' })],
] as const) {
    test(`a refresh token ${label} is rejected with 401`, async () => {
        const tokenId = crypto.randomUUID();
        rows.set(tokenId, { token_id: tokenId, user_id: USER_ID, active_org_id: TEAM_ORG });
        await rejects401(service.refresh(forge({ sub: USER_ID, tokenId })));
        assert.ok(rows.has(tokenId));
    });
}

test('a refresh token naming another user cannot use that user’s session row', async () => {
    const victimToken = crypto.randomUUID();
    rows.set(victimToken, {
        token_id: victimToken,
        user_id: 'someone-else',
        active_org_id: TEAM_ORG,
    });
    await rejects401(service.refresh(signRefreshToken({ sub: USER_ID, tokenId: victimToken })));
    assert.ok(rows.has(victimToken));
});

test('rotation: the old refresh token is single-use and the new one keeps working', async () => {
    const first = seedSession();
    const rotated = await service.refresh(first);

    await rejects401(service.refresh(first));

    const again = await service.refresh(rotated.refreshToken);
    assert.equal(verifyAccessToken(again.accessToken).sub, USER_ID);
    assert.equal(rows.size, 1, 'exactly one live session after two rotations');
});

test('refresh after org removal: the revoked session can neither refresh nor switch org', async () => {
    const before = seedSession();
    const issued = await service.refresh(before);
    assert.equal(verifyAccessToken(issued.accessToken).org_id, TEAM_ORG);

    memberships.delete(TEAM_ORG);
    await sequelize.transaction(async (t) => revokeRefreshTokens(ACCOUNT_ID, t as never));

    assert.equal(rows.size, 0);
    await rejects401(service.refresh(issued.refreshToken));
    await rejects401(
        new SwitchOrgService().switchOrg({
            callerId: USER_ID,
            refreshToken: issued.refreshToken,
            organizationId: TEAM_ORG,
        }),
    );
});

test('documented bound: an access token minted before removal stays valid only until it expires', async () => {
    const issued = await service.refresh(seedSession());
    memberships.delete(TEAM_ORG);
    await sequelize.transaction(async (t) => revokeRefreshTokens(ACCOUNT_ID, t as never));

    assert.equal(verifyAccessToken(issued.accessToken).org_id, TEAM_ORG);
    const { iat, exp } = jwt.decode(issued.accessToken) as { iat: number; exp: number };
    assert.ok(exp - iat <= 15 * 60, 'removal exposure is bounded by JWT_EXPIRES_IN');
});

test('a session whose membership was removed falls back to the personal org on refresh', async () => {
    const token = seedSession(TEAM_ORG);
    memberships.delete(TEAM_ORG);
    const result = await service.refresh(token);
    assert.notEqual(verifyAccessToken(result.accessToken).org_id, TEAM_ORG);
    const next = rows.get(verifyRefreshToken(result.refreshToken).tokenId);
    assert.notEqual(next?.active_org_id, TEAM_ORG);
});
