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
process.env.ORGS_ENABLED = 'true';

const { Op } = await import('sequelize');
const { sequelize } = await import('@/db/sequalize');
const { Membership, Organization, OrgEventOutbox } = await import('@/db');
const { reconcileOrganizations, startOrgReconciler, stopOrgReconciler } =
    await import('@/service/organizations/org-reconcile.service');

interface Org {
    id: string;
    owner_account_id: string;
}
interface Member {
    organization_id: string;
    account_id: string;
    role: string;
    version: number;
    removed_at: Date | null;
}
interface Event {
    routing_key: string;
    payload: Record<string, unknown>;
}

const rig = (orgs: Org[], members: Member[], lockHeld = true) => {
    const events: Event[] = [];
    const pages: (string | null)[] = [];
    const mocks = [
        mock.method(sequelize, 'transaction', async (cb: (t: object) => unknown) => cb({})),
        mock.method(sequelize, 'query', async () => [{ locked: lockHeld }]),
        mock.method(
            Organization,
            'findAll',
            async (o: { where: { id?: Record<symbol, string> }; limit: number }) => {
                const after = o.where.id?.[Op.gt] ?? null;
                pages.push(after);
                return orgs
                    .filter((org) => after === null || org.id > after)
                    .sort((a, b) => a.id.localeCompare(b.id))
                    .slice(0, o.limit);
            },
        ),
        mock.method(
            Membership,
            'findAll',
            async (o: { where: { organization_id: Record<symbol, string[]> } }) =>
                members.filter((m) => o.where.organization_id[Op.in]!.includes(m.organization_id)),
        ),
        mock.method(OrgEventOutbox, 'create', async (row: Event) => {
            events.push(row);
        }),
    ];
    return { events, pages, restore: () => mocks.forEach((m) => m.mock.restore()) };
};

const member = (
    org: string,
    account: string,
    role: string,
    version: number,
    removed = false,
): Member => ({
    organization_id: org,
    account_id: account,
    role,
    version,
    removed_at: removed ? new Date() : null,
});

test('every organization is re-announced: owner as org.created, others as changed or removed, at their current versions', async () => {
    const r = rig(
        [{ id: 'org-a', owner_account_id: 'owner' }],
        [
            member('org-a', 'owner', 'owner', 3),
            member('org-a', 'dev', 'developer', 5),
            member('org-a', 'gone', 'viewer', 7, true),
        ],
    );
    try {
        const result = await reconcileOrganizations();

        assert.deepEqual(result, { status: 'done', organizations: 1, events: 3, inconsistent: 0 });
        assert.deepEqual(r.events, [
            {
                organization_id: 'org-a',
                routing_key: 'org.created',
                payload: { organization_id: 'org-a', owner_account_id: 'owner', version: 3 },
            },
            {
                organization_id: 'org-a',
                routing_key: 'org.membership.changed',
                payload: {
                    organization_id: 'org-a',
                    account_id: 'dev',
                    role: 'developer',
                    version: 5,
                },
            },
            {
                organization_id: 'org-a',
                routing_key: 'org.membership.removed',
                payload: { organization_id: 'org-a', account_id: 'gone', version: 7 },
            },
        ]);
    } finally {
        r.restore();
    }
});

test('an organization without an active owner membership skips org.created but still re-announces members', async () => {
    const r = rig(
        [{ id: 'org-a', owner_account_id: 'owner' }],
        [member('org-a', 'owner', 'owner', 2, true), member('org-a', 'dev', 'admin', 4)],
    );
    try {
        const result = await reconcileOrganizations();

        assert.equal(result.inconsistent, 1);
        assert.deepEqual(
            r.events.map((e) => `${e.routing_key}:${String(e.payload.account_id)}`),
            ['org.membership.removed:owner', 'org.membership.changed:dev'],
        );
    } finally {
        r.restore();
    }
});

test('organizations are paged by id until none are left', async () => {
    const orgs = Array.from({ length: 450 }, (_, i) => ({
        id: `org-${String(i).padStart(4, '0')}`,
        owner_account_id: `owner-${i}`,
    }));
    const r = rig(
        orgs,
        orgs.map((o, i) => member(o.id, `owner-${i}`, 'owner', 1)),
    );
    try {
        const result = await reconcileOrganizations();

        assert.equal(result.organizations, 450);
        assert.equal(result.events, 450);
        assert.deepEqual(r.pages, [null, 'org-0199', 'org-0399', 'org-0449']);
    } finally {
        r.restore();
    }
});

test('a pass already running elsewhere makes this one stop without enqueueing', async () => {
    const r = rig(
        [{ id: 'org-a', owner_account_id: 'owner' }],
        [member('org-a', 'owner', 'owner', 1)],
        false,
    );
    try {
        const result = await reconcileOrganizations();

        assert.equal(result.status, 'busy');
        assert.equal(r.events.length, 0);
    } finally {
        r.restore();
    }
});

test('the scheduler is off at zero hours and starts once otherwise', () => {
    try {
        assert.equal(startOrgReconciler(0), false);
        assert.equal(startOrgReconciler(6, 60_000), true);
        assert.equal(startOrgReconciler(6, 60_000), false);
    } finally {
        stopOrgReconciler();
    }
});
