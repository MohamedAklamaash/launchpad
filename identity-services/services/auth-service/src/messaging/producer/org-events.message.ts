import { ResilientAmqpPublisher, ORG_EVENT_EXCHANGE } from '@launchpad/common';
import { env } from '@/config/env';
import { logger } from '@/utils/logger';

export const orgEventsPublisher = new ResilientAmqpPublisher({
    url: env.RABBITMQ_URL,
    exchange: ORG_EVENT_EXCHANGE,
    exchangeType: 'topic',
    maxRetries: env.AMQP_MAX_RETRIES,
    retryDelay: env.AMQP_RETRY_DELAY_MS,
    maxBufferSize: 200,
    name: 'auth-org-events',
});

export const InitOrgEventsPublisher = async () => {
    if (!env.ORGS_ENABLED) {
        return;
    }
    orgEventsPublisher.enableConfirms();
    if (!env.RABBITMQ_URL) {
        logger.error('RABBITMQ_URL not set in auth service');
        return;
    }
    await orgEventsPublisher.connect();
    logger.info('Auth service org.events publisher initialized');
};

export const publishOutboxEvent = (
    routingKey: string,
    payload: Record<string, unknown>,
    occuredAt: Date,
) => {
    const event = {
        type: routingKey,
        payload,
        occured_at: occuredAt.toISOString(),
        metadata: { version: 1 },
    };
    orgEventsPublisher.publish(routingKey, Buffer.from(JSON.stringify(event)), {
        contentType: 'application/json',
        persistent: true,
    });
};

export const closeOrgEventsPublisher = async () => {
    if (!env.ORGS_ENABLED) {
        return;
    }
    await orgEventsPublisher.close();
    logger.info('Auth service org.events publisher closed');
};
