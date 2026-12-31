import { mock } from 'node:test';

export const stubOutbox = async () => {
    const { OrgEventOutbox } = await import('@/db');
    const { publishOutboxEvent } = await import('@/messaging/producer/org-events.message');
    const rows: { routing_key: string; payload: Record<string, unknown> }[] = [];
    const spy = mock.method(OrgEventOutbox, 'create', async (attrs: (typeof rows)[number]) => {
        rows.push(attrs);
        publishOutboxEvent(attrs.routing_key, attrs.payload, new Date());
        return attrs;
    });
    return { rows, restore: () => spy.mock.restore() };
};
