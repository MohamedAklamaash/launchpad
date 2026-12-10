import { initModels } from '@/db';
import { sequelize, closeDatabase } from '@/db/sequalize';
import { env } from '@/config/env';
import {
    InitOrgEventsPublisher,
    closeOrgEventsPublisher,
    orgEventsPublisher,
} from '@/messaging/producer/org-events.message';
import { drainOutboxFully } from '@/service/organizations/org-event-outbox.service';
import { reconcileOrganizations } from '@/service/organizations/org-reconcile.service';
import { logger } from '@/utils/logger';

const main = async (): Promise<number> => {
    if (!env.ORGS_ENABLED) {
        throw new Error('ORGS_ENABLED must be true for this script (no org events otherwise)');
    }
    await sequelize.authenticate();
    await initModels();
    await InitOrgEventsPublisher();
    if (!orgEventsPublisher.isConnected()) {
        throw new Error('org.events publisher is not connected');
    }

    const result = await reconcileOrganizations();
    logger.info({ result }, 'reconcile-orgs enqueued');
    if (result.status === 'busy') return 4;
    const pending = await drainOutboxFully();
    if (pending > 0) {
        logger.error(
            { pending },
            'events are still pending in the outbox - the running service will deliver them',
        );
        return 3;
    }
    return result.inconsistent > 0 ? 2 : 0;
};

main()
    .then(async (code) => {
        await closeOrgEventsPublisher();
        await closeDatabase();
        process.exitCode = code;
    })
    .catch(async (error: unknown) => {
        logger.error(error, 'reconcile-orgs failed');
        await closeOrgEventsPublisher().catch(() => undefined);
        await closeDatabase();
        process.exitCode = 1;
    });
