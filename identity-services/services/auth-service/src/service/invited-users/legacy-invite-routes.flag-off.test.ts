import { test } from 'node:test';
import assert from 'node:assert/strict';

process.env.ORGS_ENABLED = 'false';
const { createHarness } = await import('@/test-support/org-invitation-harness');

test('flag off: legacy list and remove routes are mounted (auth is checked, not a 404)', async () => {
    const h = await createHarness();
    try {
        const id = '11111111-1111-4111-8111-111111111111';
        const list = await h.call('GET', '/auth/invited-users');
        const remove = await h.call('DELETE', `/auth/invited-users/${id}`);
        assert.equal(list.status, 401);
        assert.equal(remove.status, 401);
    } finally {
        await h.close();
    }
});
