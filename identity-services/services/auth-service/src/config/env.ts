import 'dotenv/config';
import { createEnv, z } from '@launchpad/common';
import { parseFlagDefaultOn } from './flag';

const requiresFrontendUrl = ['production', 'staging'].includes(process.env.NODE_ENV ?? '');

const envSchema = z.object({
    NODE_ENV: z.enum(['development', 'test', 'staging', 'production']),
    AUTH_SERVICE_PORT: z.coerce.number().default(3000),
    INTERNAL_API_TOKEN: z.string(),

    DATABASE_USER_NAME: z.string(),
    DATABASE_PASSWORD: z.string(),
    DATABASE_HOST: z.string(),
    DATABASE_PORT: z.coerce.number().default(5432),
    DATABASE_NAME: z.string(),
    DATABASE_SSL: z.preprocess((v) => v === 'true' || v === true, z.boolean()).default(false),
    DATABASE_SSL_REJECT_UNAUTHORIZED: z
        .preprocess((v) => v === 'true' || v === true, z.boolean())
        .default(false),

    AUTH_DB_URL: z.url(),

    DB_POOL_MAX: z.coerce.number().default(25),
    DB_POOL_MIN: z.coerce.number().default(2),
    DB_POOL_ACQUIRE_MS: z.coerce.number().default(30_000),
    DB_POOL_IDLE_MS: z.coerce.number().default(10_000),

    JWT_SECRET: z.string(),
    JWT_REFRESH_SECRET: z.string(),
    JWT_EXPIRES_IN: z.string(),
    JWT_REFRESH_EXPIRES_IN: z.string(),

    GATEWAY_URL: z.url().refine(
        (u) => {
            try {
                const url = new URL(u);
                // Origin only: reject any path, query, or fragment. GITHUB_REDIRECT_URI is
                // derived from this, and a stray ?x= or #y would corrupt the OAuth callback.
                return (
                    (url.pathname === '/' || url.pathname === '') &&
                    url.search === '' &&
                    url.hash === ''
                );
            } catch {
                return false;
            }
        },
        {
            message:
                'GATEWAY_URL must be scheme://host[:port] only (no path, query, or fragment). Use just the origin.',
        },
    ),

    FRONTEND_URL: requiresFrontendUrl ? z.url() : z.url().default('http://localhost:3000'),

    GITHUB_TOKEN: z.string(),
    GITHUB_CLIENT_ID: z.string(),
    GITHUB_CLIENT_SECRET: z.string(),
    // Comma list of base64 32-byte AES keys sealing users.metadata.github.token; the
    // first encrypts, all decrypt. Required outside NODE_ENV development/test (parsed and
    // enforced by utils/github-token-crypto.ts at boot). Same value as application-service.
    GITHUB_TOKEN_ENCRYPTION_KEYS: z.string().optional(),
    // Optional: when unset, derived from GATEWAY_URL below. Override only for non-standard local setups.
    GITHUB_REDIRECT_URI: z.string().optional(),

    REDIS_HOST: z.string(),
    REDIS_PORT: z.coerce.number().default(6379),
    REDIS_PASSWORD: z.string(),
    REDIS_DB: z.coerce.number().default(0),
    REDIS_USERNAME: z.string().optional().default('default'),

    RABBITMQ_URL: z.string(),

    CB_FAILURE_THRESHOLD: z.coerce.number().default(5),
    CB_TIMEOUT_MS: z.coerce.number().default(30_000),
    CB_SUCCESS_THRESHOLD: z.coerce.number().default(2),

    HTTP_REQUEST_TIMEOUT_MS: z.coerce.number().default(5_000),
    AMQP_MAX_RETRIES: z.coerce.number().default(0),
    AMQP_RETRY_DELAY_MS: z.coerce.number().default(1_000),
    AMQP_PREFETCH_COUNT: z.coerce.number().default(10),

    // F9: gates every behavior change the Organizations/Membership work introduces.
    // Ticket 1 (Account table + backfill) reads nothing behind this flag yet — it exists
    // now so later F9 tickets don't need to touch env.ts again to use it.
    ORGS_ENABLED: z.preprocess(parseFlagDefaultOn, z.boolean()),

    // Same name and default as infrastructure-service's exit-export freshness window.
    // Ownership transfer is gated by that exact window so the two cannot drift apart.
    // Sent org.events outbox rows older than this are deleted by the dispatcher (hourly).
    ORG_EVENT_OUTBOX_RETENTION_DAYS: z.coerce.number().int().positive().default(7),

    EXIT_EXPORT_REAUTH_MAX_AGE_SECONDS: z.coerce.number().int().positive().default(600),
});

const parsedEnv = createEnv(envSchema, {
    serviceName: 'auth-service',
    source: process.env,
});

// GitHub re-validates redirect_uri at token exchange; it must match the public-facing gateway URL the
// browser actually hits (not the in-container hostname), so we derive it from GATEWAY_URL by default.
const gatewayUrl = parsedEnv.GATEWAY_URL.replace(/\/+$/, '');

export const env = {
    ...parsedEnv,
    GITHUB_REDIRECT_URI: parsedEnv.GITHUB_REDIRECT_URI ?? `${gatewayUrl}/api/user/callback`,
} as const;

export type Env = typeof env;
