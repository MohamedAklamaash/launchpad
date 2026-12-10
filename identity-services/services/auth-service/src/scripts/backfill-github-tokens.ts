import {
    AUTH_EVENT_EXCHANGE,
    AUTH_USER_REGISTERED_ROUTING_KEY,
    ResilientAmqpPublisher,
} from '@launchpad/common';
import { env } from '@/config/env';
import { initModels } from '@/db';
import { closeDatabase, sequelize } from '@/db/sequalize';
import { backfillGithubTokens } from '@/service/github-token-backfill.service';
import { githubTokenKeys } from '@/utils/github-token-crypto';
import { logger } from '@/utils/logger';

const main = async () => {
    const keys = githubTokenKeys();
    await sequelize.authenticate();
    await initModels();

    const republish = !process.argv.includes('--no-republish');
    const publisher = new ResilientAmqpPublisher({
        url: env.RABBITMQ_URL,
        exchange: AUTH_EVENT_EXCHANGE,
        exchangeType: 'topic',
        maxRetries: env.AMQP_MAX_RETRIES,
        retryDelay: env.AMQP_RETRY_DELAY_MS,
        name: 'auth-github-token-backfill',
    });
    if (republish) {
        publisher.enableConfirms();
        await publisher.connect();
    }

    try {
        const result = await backfillGithubTokens({
            keys,
            republish: republish
                ? (payload) =>
                      publisher.publish(
                          AUTH_USER_REGISTERED_ROUTING_KEY,
                          Buffer.from(
                              JSON.stringify({
                                  type: AUTH_USER_REGISTERED_ROUTING_KEY,
                                  payload,
                                  occured_at: new Date().toISOString(),
                                  metadata: { version: 1 },
                              }),
                          ),
                          { contentType: 'application/json', persistent: true },
                      )
                : undefined,
            flush: republish ? () => publisher.waitForConfirms() : undefined,
        });
        logger.info({ result }, 'backfill-github-tokens finished');
        if (result.failed > 0) process.exitCode = 1;
    } finally {
        if (republish) await publisher.close();
    }
};

main()
    .then(() => closeDatabase())
    .catch(async (error: unknown) => {
        logger.error(
            { reason: error instanceof Error ? error.message : 'unknown' },
            'backfill-github-tokens failed',
        );
        await closeDatabase();
        process.exitCode = 1;
    });
