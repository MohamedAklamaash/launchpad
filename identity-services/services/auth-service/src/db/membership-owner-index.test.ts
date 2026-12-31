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

const { sequelize } = await import('@/db/sequalize');
const {
    initModels,
    MEMBERSHIPS_ONE_OWNER_PER_ORG_INDEX_SQL,
    MEMBERSHIPS_ONE_OWNER_PER_ORG_LEGACY_INDEX_NAME,
} = await import('@/db');

test('the memberships owner partial unique index is scoped to role = owner, excludes tombstoned rows, per organization_id, and idempotent', () => {
    const sql = MEMBERSHIPS_ONE_OWNER_PER_ORG_INDEX_SQL;

    assert.match(sql, /CREATE UNIQUE INDEX IF NOT EXISTS/i);
    assert.match(sql, /ON memberships \(organization_id\)/i);
    assert.match(sql, /WHERE role = 'owner'/i);
    assert.match(sql, /removed_at IS NULL/i);
});

test('the legacy ticket-2 owner index (no removed_at exclusion) is dropped, not redefined under its old name', () => {
    assert.notEqual(
        MEMBERSHIPS_ONE_OWNER_PER_ORG_LEGACY_INDEX_NAME,
        'memberships_one_owner_per_org_active',
    );
    assert.doesNotMatch(
        MEMBERSHIPS_ONE_OWNER_PER_ORG_INDEX_SQL,
        new RegExp(`\\b${MEMBERSHIPS_ONE_OWNER_PER_ORG_LEGACY_INDEX_NAME}\\b`),
    );
});

test('initModels actually issues the owner-index SQL on boot, not just defines the constant', async () => {
    const syncSpy = mock.method(sequelize, 'sync', async () => undefined);
    const queries: string[] = [];
    const querySpy = mock.method(sequelize, 'query', async (sql: string) => {
        queries.push(sql);
        return [];
    });

    try {
        await initModels();
        assert.ok(
            queries.includes(MEMBERSHIPS_ONE_OWNER_PER_ORG_INDEX_SQL),
            'applyPendingSchemaPatches must run the owner-index SQL during initModels',
        );
        assert.ok(
            queries.some((q) => /ADD COLUMN IF NOT EXISTS removed_at/i.test(q)),
            'applyPendingSchemaPatches must add the removed_at column',
        );
        assert.ok(
            queries.some((q) =>
                new RegExp(
                    `DROP INDEX IF EXISTS ${MEMBERSHIPS_ONE_OWNER_PER_ORG_LEGACY_INDEX_NAME}`,
                    'i',
                ).test(q),
            ),
            'applyPendingSchemaPatches must drop the legacy owner index by its old name',
        );
    } finally {
        syncSpy.mock.restore();
        querySpy.mock.restore();
    }
});
