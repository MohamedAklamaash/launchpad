import 'dotenv/config';
import { createEnv, z } from '@launchpad/common';
import { parseFlagDefaultOff, parseFlagDefaultOn } from './flag';

const requiresFrontendUrl = ['production', 'staging'].includes(process.env.NODE_ENV ?? '');

const blankAsUnset = (v: unknown) => (typeof v === 'string' && v.trim() === '' ? undefined : v);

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
    GITHUB_TOKEN_ENCRYPTION_KEYS: z.string().optional(),
    GITHUB_REDIRECT_URI: z.string().optional(),
    GITHUB_WEB_URL: z.preprocess(blankAsUnset, z.url().default('https://github.com')),
    GITHUB_API_URL: z.preprocess(blankAsUnset, z.url().default('https://api.github.com')),

    GOOGLE_CLIENT_ID: z.preprocess(blankAsUnset, z.string().optional()),
    GOOGLE_CLIENT_SECRET: z.preprocess(blankAsUnset, z.string().optional()),
    GOOGLE_REDIRECT_URI: z.preprocess(blankAsUnset, z.string().optional()),
    GOOGLE_DISCOVERY_URL: z.preprocess(blankAsUnset, z.url().optional()),
    GOOGLE_SIGNIN_ENABLED: z.preprocess(parseFlagDefaultOff, z.boolean()),
    GITLAB_SIGNIN_ENABLED: z.preprocess(parseFlagDefaultOff, z.boolean()),
    GITLAB_CLIENT_ID: z.preprocess(blankAsUnset, z.string().optional()),
    GITLAB_CLIENT_SECRET: z.preprocess(blankAsUnset, z.string().optional()),
    GITLAB_BASE_URL: z.preprocess(blankAsUnset, z.url().default('https://gitlab.com')),
    GITLAB_REDIRECT_URI: z.preprocess(blankAsUnset, z.string().optional()),
    BITBUCKET_SIGNIN_ENABLED: z.preprocess(parseFlagDefaultOff, z.boolean()),
    BITBUCKET_CLIENT_ID: z.preprocess(blankAsUnset, z.string().optional()),
    BITBUCKET_CLIENT_SECRET: z.preprocess(blankAsUnset, z.string().optional()),
    BITBUCKET_REDIRECT_URI: z.preprocess(blankAsUnset, z.string().optional()),
    BITBUCKET_WEB_URL: z.preprocess(blankAsUnset, z.url().default('https://bitbucket.org')),
    BITBUCKET_API_URL: z.preprocess(blankAsUnset, z.url().default('https://api.bitbucket.org/2.0')),
    EMAIL_SIGNUP_ENABLED: z.preprocess(parseFlagDefaultOff, z.boolean()),
    SIGNUP_MAX_PER_EMAIL_PER_HOUR: z.coerce.number().int().min(1).default(3),
    SIGNUP_MAX_PER_IP_PER_HOUR: z.coerce.number().int().min(1).default(20),
    DEPLOY_ENV: z.string().default('production'),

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

    ORGS_ENABLED: z.preprocess(parseFlagDefaultOn, z.boolean()),

    ORG_EVENT_OUTBOX_RETENTION_DAYS: z.coerce.number().int().positive().default(7),
    ORG_RECONCILE_INTERVAL_HOURS: z.coerce.number().min(0).default(6),

    API_TOKENS_ENABLED: z.preprocess(parseFlagDefaultOff, z.boolean()),
    API_TOKEN_RATE_LIMIT_PER_MINUTE: z.coerce.number().int().positive().default(120),

    EXIT_EXPORT_REAUTH_MAX_AGE_SECONDS: z.coerce.number().int().positive().default(600),
});

const parsedEnv = createEnv(envSchema, {
    serviceName: 'auth-service',
    source: process.env,
});

if (parsedEnv.GOOGLE_DISCOVERY_URL && parsedEnv.DEPLOY_ENV === 'production') {
    throw new Error(
        'GOOGLE_DISCOVERY_URL overrides Google sign-in and is refused when DEPLOY_ENV=production',
    );
}

const githubOverridden =
    parsedEnv.GITHUB_WEB_URL !== 'https://github.com' ||
    parsedEnv.GITHUB_API_URL !== 'https://api.github.com';
if (githubOverridden && parsedEnv.DEPLOY_ENV === 'production') {
    throw new Error(
        'GITHUB_WEB_URL and GITHUB_API_URL point GitHub sign-in elsewhere and are refused when DEPLOY_ENV=production',
    );
}

const bitbucketOverridden =
    parsedEnv.BITBUCKET_WEB_URL !== 'https://bitbucket.org' ||
    parsedEnv.BITBUCKET_API_URL !== 'https://api.bitbucket.org/2.0';
if (bitbucketOverridden && parsedEnv.DEPLOY_ENV === 'production') {
    throw new Error(
        'BITBUCKET_WEB_URL and BITBUCKET_API_URL point Bitbucket sign-in elsewhere and are refused when DEPLOY_ENV=production',
    );
}
if (
    parsedEnv.DEPLOY_ENV === 'production' &&
    new URL(parsedEnv.GITLAB_BASE_URL).protocol !== 'https:'
) {
    throw new Error('GITLAB_BASE_URL must be https when DEPLOY_ENV=production');
}

const gatewayUrl = parsedEnv.GATEWAY_URL.replace(/\/+$/, '');

export const env = {
    ...parsedEnv,
    GITHUB_WEB_URL: parsedEnv.GITHUB_WEB_URL.replace(/\/+$/, ''),
    GITHUB_API_URL: parsedEnv.GITHUB_API_URL.replace(/\/+$/, ''),
    GITHUB_REDIRECT_URI: parsedEnv.GITHUB_REDIRECT_URI ?? `${gatewayUrl}/api/user/callback`,
    GOOGLE_REDIRECT_URI: parsedEnv.GOOGLE_REDIRECT_URI ?? `${gatewayUrl}/api/user/google/callback`,
    GITLAB_BASE_URL: parsedEnv.GITLAB_BASE_URL.replace(/\/+$/, ''),
    GITLAB_REDIRECT_URI:
        parsedEnv.GITLAB_REDIRECT_URI ?? `${gatewayUrl}/api/user/oauth/gitlab/callback`,
    BITBUCKET_WEB_URL: parsedEnv.BITBUCKET_WEB_URL.replace(/\/+$/, ''),
    BITBUCKET_API_URL: parsedEnv.BITBUCKET_API_URL.replace(/\/+$/, ''),
    BITBUCKET_REDIRECT_URI:
        parsedEnv.BITBUCKET_REDIRECT_URI ?? `${gatewayUrl}/api/user/oauth/bitbucket/callback`,
} as const;

export type Env = typeof env;
