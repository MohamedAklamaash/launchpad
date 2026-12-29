export const EXIT = {
    ok: 0,
    generic: 1,
    usage: 2,
    auth: 3,
    forbidden: 4,
    notFound: 5,
    rateLimited: 6,
    unavailable: 7,
} as const;

export class UsageError extends Error {
    override name = 'UsageError';
}

export class NetworkError extends Error {
    override name = 'NetworkError';
}

export class ApiError extends Error {
    override name = 'ApiError';
    constructor(
        readonly status: number,
        message: string,
        readonly code?: string,
        readonly retryAfter?: number,
    ) {
        super(message);
    }
}

export function exitCodeFor(err: unknown): number {
    if (err instanceof UsageError) return EXIT.usage;
    if (err instanceof NetworkError) return EXIT.unavailable;
    if (err instanceof ApiError) {
        if (err.status === 401) return EXIT.auth;
        if (err.status === 403) return EXIT.forbidden;
        if (err.status === 404) return EXIT.notFound;
        if (err.status === 429) return EXIT.rateLimited;
        if (err.status === 503) return EXIT.unavailable;
    }
    return EXIT.generic;
}

export interface ErrorContext {
    needsDeploy?: boolean;
}

export function friendlyMessage(err: unknown, ctx: ErrorContext = {}): string {
    if (err instanceof NetworkError) return `Cannot reach Launchpad: ${err.message}`;
    if (!(err instanceof ApiError)) return err instanceof Error ? err.message : String(err);
    switch (err.code) {
        case 'token_expired':
            return 'This token has expired. Create a new token in Settings > API tokens, then run `launchpad login`.';
        case 'token_revoked':
            return 'This token was revoked. Create a new token in Settings > API tokens, then run `launchpad login`.';
        case 'token_invalid':
            return 'The token was not accepted. Check it, or create a new one in Settings > API tokens, then run `launchpad login`.';
        case 'scope_insufficient':
            return ctx.needsDeploy
                ? 'This command needs the `deploy` scope. Create a token with the deploy scope in Settings > API tokens.'
                : `Not allowed for API tokens: ${err.message}`;
        default:
            break;
    }
    if (err.status === 401) {
        return 'Not signed in or the token was rejected. Run `launchpad login` with a token from Settings > API tokens.';
    }
    if (err.status === 429) {
        const wait = err.retryAfter !== undefined ? ` Retry after ${err.retryAfter}s.` : '';
        return `Rate limited.${wait}`;
    }
    if (err.status === 503) return `Launchpad is unavailable: ${err.message}`;
    return err.message;
}
