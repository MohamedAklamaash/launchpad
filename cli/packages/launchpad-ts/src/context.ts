import {
    ApiError,
    configPath,
    DEFAULT_API_URL,
    LaunchpadClient,
    readConfig,
    UsageError,
} from 'launchpad-api-client';
import pkg from '../package.json' with { type: 'json' };
import type { Io } from './io';
import type { Out } from './output';

export const VERSION: string = pkg.version;

export interface Options {
    json: boolean;
    apiUrl?: string;
    insecureHttp: boolean;
    token?: string;
    infra?: string;
    follow: boolean;
    lines?: string;
    minutes?: string;
    container?: string;
    previous: boolean;
    to?: string;
    yes: boolean;
}

export interface Ctx {
    io: Io;
    out: Out;
    opts: Options;
}

export function resolveApiUrl(ctx: Ctx, stored?: string): string {
    return ctx.opts.apiUrl || ctx.io.env.LAUNCHPAD_API_URL || stored || DEFAULT_API_URL;
}

export async function clientFor(ctx: Ctx): Promise<LaunchpadClient> {
    const stored = await readConfig(configPath(ctx.io.env));
    const token = ctx.io.env.LAUNCHPAD_TOKEN || stored.token;
    if (!token) {
        throw new ApiError(
            401,
            'Not logged in. Run `launchpad login` or set LAUNCHPAD_TOKEN. Create a token in Settings > API tokens.',
            'not_logged_in',
        );
    }
    return new LaunchpadClient({
        apiUrl: resolveApiUrl(ctx, stored.apiUrl),
        token,
        insecureHttp: ctx.opts.insecureHttp,
        fetchImpl: ctx.io.fetchImpl,
        userAgent: `launchpad-ts/${VERSION}`,
        retryDelayMs: Number(ctx.io.env.LAUNCHPAD_RETRY_DELAY_MS ?? 300),
    });
}

export function positiveInt(
    value: string | undefined,
    name: string,
    max: number,
    dflt: number,
): number {
    if (value === undefined) return dflt;
    const n = Number(value);
    if (!Number.isInteger(n) || n < 1 || n > max) {
        throw new UsageError(`--${name} must be an integer between 1 and ${max}`);
    }
    return n;
}
