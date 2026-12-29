import { test, mock } from 'node:test';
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
process.env.JWT_REFRESH_EXPIRES_IN = '7d';
process.env.GATEWAY_URL = 'http://localhost:8000';
process.env.GITHUB_TOKEN = 'ghp_test';
process.env.GITHUB_CLIENT_ID = 'test';
process.env.GITHUB_CLIENT_SECRET = 'test';
process.env.REDIS_HOST = '127.0.0.1';
process.env.REDIS_PORT = '1';
process.env.REDIS_PASSWORD = 'test';
process.env.RABBITMQ_URL = 'amqp://guest:guest@127.0.0.1:1/';
process.env.ORGS_ENABLED = 'false';
process.env.GITHUB_TOKEN_ENCRYPTION_KEYS = Buffer.alloc(32, 7).toString('base64');

const { sequelize } = await import('@/db/sequalize');
const { InvitedUser: __InvitedUser } = await import('@/db');
mock.method(sequelize, 'query', async () => []);
mock.method(__InvitedUser, 'findOne', async () => null);
const { InvitedUser, RefreshToken, User } = await import('@/db');
const { UserFacadeService } = await import('@/service/user.facade.service');
const { userCreatedPublisher } = await import('@/messaging/producer/user-created.message');
const { signAccessToken } = await import('@/utils/handle-token');
const { githubTokenKeys, openGithubToken } = await import('@/utils/github-token-crypto');
const { backfillGithubTokens } = await import('@/service/github-token-backfill.service');
const { logger } = await import('@/utils/logger');

const PLAINTEXT = 'gho_secret_value_never_leaks';
const service = new UserFacadeService();

const fakeUser = (
    metadata: Record<string, unknown>,
    id = '11111111-1111-1111-1111-111111111111',
) => {
    const user = {
        id,
        email: 'octocat@example.com',
        user_name: 'octocat',
        role: 'super_admin',
        infra_id: [] as string[],
        account_id: 'linked',
        created_at: new Date(),
        updated_at: new Date(),
        profile_url: null as string | null,
        metadata,
        saves: 0,
        changed() {},
        async save() {
            user.saves += 1;
            return user;
        },
    };
    return user;
};

const tokenOf = (metadata: unknown) =>
    ((metadata as { github: { token: string } }).github ?? {}).token;

test('upsertUser stores and publishes only the sealed token', async () => {
    const existing = fakeUser({ github: { id: '12345', token: 'old-plaintext' } });
    const published: Buffer[] = [];
    const spies = [
        mock.method(sequelize, 'transaction', async (cb: (t: object) => unknown) =>
            cb({ afterCommit: () => undefined }),
        ),
        mock.method(User, 'findOne', async () => existing),
        mock.method(InvitedUser, 'findOne', async () => null),
        mock.method(RefreshToken, 'create', async (a: object) => ({ ...a, token_id: 't' })),
        mock.method(userCreatedPublisher, 'publish', (_k: string, body: Buffer) => {
            published.push(body);
        }),
    ];
    try {
        await service.upsertUser({
            token: PLAINTEXT,
            github_id: '12345',
            username: 'octocat',
            avatar_url: 'https://example.com/a.png',
            email: 'octocat@example.com',
        });
        const stored = tokenOf(existing.metadata);
        assert.ok(stored.startsWith('enc:v1:'));
        assert.equal(openGithubToken(stored, githubTokenKeys()).token, PLAINTEXT);
        assert.equal(published.length, 1);
        const event = published[0]!.toString();
        assert.ok(!event.includes(PLAINTEXT), 'auth.user.registered must not carry the plaintext');
        assert.ok(event.includes(stored));
    } finally {
        spies.forEach((s) => s.mock.restore());
    }
});

test('/user/me never returns the token, sealed or not, and reseals legacy plaintext', async () => {
    const user = fakeUser({ github: { id: '12345', token: PLAINTEXT, username: 'octocat' } });
    const spy = mock.method(User, 'findByPk', async () => user);
    try {
        const session = signAccessToken({
            sub: user.id,
            email: user.email,
            user_name: user.user_name,
            role: 'super_admin',
        });
        const body = JSON.stringify(await service.getUserFromToken(session));
        assert.ok(!body.includes(PLAINTEXT));
        assert.ok(!body.includes('enc:v1:'));
        assert.ok(body.includes('octocat'));
        assert.equal(user.saves, 1);
        assert.ok(tokenOf(user.metadata).startsWith('enc:v1:'));
    } finally {
        spy.mock.restore();
    }
});

test('backfill seals plaintext once, is idempotent, republishes no plaintext, logs no token', async () => {
    const keys = githubTokenKeys();
    const legacy = fakeUser(
        { github: { token: PLAINTEXT } },
        '00000000-0000-0000-0000-000000000001',
    );
    const broken = fakeUser(
        { github: { token: 'enc:v1:deadbeef:AAAA' } },
        '00000000-0000-0000-0000-000000000002',
    );
    const invited = fakeUser({}, '00000000-0000-0000-0000-000000000003');
    const rows = [legacy, broken, invited];
    const findAll = mock.method(User, 'findAll', async (q: { where: { id?: object } }) =>
        q.where.id ? [] : rows,
    );
    const logged: string[] = [];
    const logSpy = mock.method(logger, 'error', (...args: unknown[]) => {
        logged.push(JSON.stringify(args));
    });
    try {
        const events: string[] = [];
        const first = await backfillGithubTokens({
            keys,
            republish: (p) => events.push(JSON.stringify(p)),
        });
        assert.deepEqual(first, {
            scanned: 2,
            resealed: 1,
            alreadySealed: 0,
            failed: 1,
            republished: 1,
        });
        assert.ok(tokenOf(legacy.metadata).startsWith('enc:v1:'));
        assert.ok(events.every((e) => !e.includes(PLAINTEXT)));
        assert.ok(logged.length === 1 && !logged[0]!.includes('deadbeef:AAAA'));

        const second = await backfillGithubTokens({ keys });
        assert.equal(second.resealed, 0);
        assert.equal(second.alreadySealed, 1);
        assert.equal(legacy.saves, 1);
    } finally {
        findAll.mock.restore();
        logSpy.mock.restore();
    }
});

test('rotation runbook: backfill moves old-key rows to the new key; dropping the old key too early fails them closed', async () => {
    const { parseGithubTokenKeys, sealGithubToken } = await import('@/utils/github-token-crypto');
    const { randomBytes } = await import('node:crypto');
    const key = () => randomBytes(32).toString('base64');
    const [oldKey] = parseGithubTokenKeys(key(), 'production');
    const [newKey] = parseGithubTokenKeys(key(), 'production');

    const rotated = fakeUser(
        { github: { token: sealGithubToken(PLAINTEXT, [oldKey!]) } },
        '00000000-0000-0000-0000-000000000011',
    );
    const stranded = fakeUser(
        { github: { token: sealGithubToken(PLAINTEXT, [oldKey!]) } },
        '00000000-0000-0000-0000-000000000012',
    );
    let rows = [rotated];
    const findAll = mock.method(User, 'findAll', async (q: { where: { id?: object } }) =>
        q.where.id ? [] : rows,
    );
    const logSpy = mock.method(logger, 'error', () => undefined);
    try {
        const step = await backfillGithubTokens({ keys: [newKey!, oldKey!] });
        assert.equal(step.resealed, 1);
        assert.equal(step.failed, 0);
        assert.ok(tokenOf(rotated.metadata).startsWith(`enc:v1:${newKey!.id}:`));
        assert.deepEqual(openGithubToken(tokenOf(rotated.metadata), [newKey!]), {
            token: PLAINTEXT,
            needsReseal: false,
        });

        rows = [rotated, stranded];
        const early = await backfillGithubTokens({ keys: [newKey!] });
        assert.equal(early.alreadySealed, 1);
        assert.equal(early.failed, 1);
        assert.ok(tokenOf(stranded.metadata).startsWith(`enc:v1:${oldKey!.id}:`));
        assert.equal(stranded.saves, 0);
    } finally {
        findAll.mock.restore();
        logSpy.mock.restore();
    }
});
