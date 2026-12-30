import { createApp } from './app';
import { env } from '@/config/env';
import { logger } from '@/utils/logger';
import { createServer } from 'node:http';
import { closeDatabase, connectToDatabase } from '@/db/sequalize';
import { initModels } from '@/db';
import { githubTokenKeys } from '@/utils/github-token-crypto';
import { warnIfGoogleMisconfigured } from '@/service/google/google-oidc.service';
import { warnIfOAuthMisconfigured } from '@/service/oauth/registry';
import { closePublisher, InitPublisher } from '@/messaging/producer/user-created.message';
import { startInfraConsumer, stopInfraConsumer } from '@/messaging/consumer/infra-created.consumer';
import {
    closeOrgEventsPublisher,
    InitOrgEventsPublisher,
} from '@/messaging/producer/org-events.message';
import {
    startOutboxDispatcher,
    stopOutboxDispatcher,
} from '@/service/organizations/org-event-outbox.service';
import {
    startOrgReconciler,
    stopOrgReconciler,
} from '@/service/organizations/org-reconcile.service';

const main = async () => {
    githubTokenKeys();
    warnIfGoogleMisconfigured();
    warnIfOAuthMisconfigured();
    await connectToDatabase();
    await initModels();
    await InitPublisher();
    await InitOrgEventsPublisher();
    if (env.ORGS_ENABLED) {
        startOutboxDispatcher();
        startOrgReconciler();
    }
    await startInfraConsumer();

    const app = createApp();
    const server = createServer(app);

    const shutdown = () => {
        stopOutboxDispatcher();
        stopOrgReconciler();
        Promise.all([
            closeDatabase(),
            closePublisher(),
            closeOrgEventsPublisher(),
            stopInfraConsumer(),
        ])
            .catch((error: unknown) => {
                logger.error({ error }, 'Error shutting down tasks');
            })
            .finally(() => {
                server.close(() => {
                    process.exit(0);
                });
                logger.info('Server closed!');
            });
    };

    process.on('SIGINT', shutdown);
    process.on('SIGTERM', shutdown);

    server.listen(env.AUTH_SERVICE_PORT, () => {
        logger.info(`Auth service running on port ${env.AUTH_SERVICE_PORT}`);
    });
};

void main();
