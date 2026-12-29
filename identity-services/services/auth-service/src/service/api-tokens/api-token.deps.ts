import Redis from 'ioredis';
import { Op } from 'sequelize';
import { redisConfig } from '@/client/redis';
import { env } from '@/config/env';
import { ApiToken, ApiTokenEvent, Membership, Organization } from '@/db';
import { logger } from '@/utils/logger';
import { findCredentialRow } from '@/service/organizations/switch-org.service';
import { createApiTokenService } from './api-token.service';
import type {
    ApiTokenStore,
    TokenDirectory,
    TokenEvent,
    TokenRateLimiter,
    TokenRecord,
} from './api-token.types';

const RATE_WINDOW_SECONDS = 60;

const sequelizeStore: ApiTokenStore = {
    insert: async (row) => (await ApiToken.create(row)).get({ plain: true }) as TokenRecord,
    listForUser: async (userId) =>
        (
            await ApiToken.findAll({
                where: { user_id: userId },
                order: [['created_at', 'DESC']],
                limit: 100,
            })
        ).map((row) => row.get({ plain: true }) as TokenRecord),
    findByHash: async (hash) =>
        ((await ApiToken.findOne({ where: { token_hash: hash } }))?.get({
            plain: true,
        }) as TokenRecord | undefined) ?? null,
    findForUser: async (id, userId) =>
        ((await ApiToken.findOne({ where: { id, user_id: userId } }))?.get({
            plain: true,
        }) as TokenRecord | undefined) ?? null,
    countActive: (userId, now) =>
        ApiToken.count({
            where: { user_id: userId, revoked_at: null, expires_at: { [Op.gt]: now } },
        }),
    revoke: async (id, at) => {
        await ApiToken.update({ revoked_at: at }, { where: { id, revoked_at: null } });
    },
    touch: async (id, at, ip) => {
        await ApiToken.update({ last_used_at: at, last_used_ip: ip }, { where: { id } });
    },
    recordEvent: async (event: TokenEvent) => {
        await ApiTokenEvent.create(event);
        logger.info({ event: 'api_token_event', ...event }, 'api token event');
    },
};

const sequelizeDirectory: TokenDirectory = {
    credential: async (userId) => {
        const row = await findCredentialRow(userId);
        return row && { ...row, account_id: row.account_id };
    },
    membershipRole: async (organizationId, accountId) =>
        (
            await Membership.findOne({
                where: { organization_id: organizationId, account_id: accountId, removed_at: null },
            })
        )?.role ?? null,
    organizationNames: async (ids) => {
        const orgs = await Organization.findAll({ where: { id: { [Op.in]: ids } } });
        return new Map(orgs.map((org) => [org.id, org.name]));
    },
};

const RATE_SCRIPT = `
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return {count, redis.call('TTL', KEYS[1])}
`;

const createRedisLimiter = (limitPerMinute: number): TokenRateLimiter => {
    const redis = new Redis(redisConfig);
    return {
        consume: async (tokenId) => {
            const [count, ttl] = (await redis.eval(
                RATE_SCRIPT,
                1,
                `api_token_rate:${tokenId}`,
                String(RATE_WINDOW_SECONDS),
            )) as [number, number];
            return {
                allowed: count <= limitPerMinute,
                retryAfterSeconds: ttl > 0 ? ttl : RATE_WINDOW_SECONDS,
            };
        },
    };
};

export const createProductionApiTokenService = () =>
    createApiTokenService({
        store: sequelizeStore,
        directory: sequelizeDirectory,
        limiter: createRedisLimiter(env.API_TOKEN_RATE_LIMIT_PER_MINUTE),
        orgsEnabled: env.ORGS_ENABLED,
        now: () => new Date(),
    });
