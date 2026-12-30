export type OAuthFailure =
    'oauth_unavailable' | 'oauth_email_unverified' | 'oauth_failed' | 'oauth_refresh_rejected';

export class OAuthProviderError extends Error {
    constructor(
        readonly code: OAuthFailure,
        message: string,
    ) {
        super(message);
    }
}

export interface OAuthTokens {
    accessToken: string;
    refreshToken: string | null;
    expiresAt: Date | null;
    scope: string | null;
}

export interface OAuthIdentity {
    sub: string;
    email: string;
    name: string | null;
    picture: string | null;
    username: string | null;
}

export interface OAuthProvider {
    readonly id: string;
    readonly label: string;
    readonly stateCookie: string;
    readonly connectionBaseUrl: string;
    readonly redirectUri: string;
    enabled(): boolean;
    warnIfMisconfigured(): void;
    authorizeUrl(state: string): string;
    exchangeCode(code: string, state: string): Promise<OAuthTokens>;
    refresh(refreshToken: string): Promise<OAuthTokens>;
    fetchIdentity(accessToken: string): Promise<OAuthIdentity>;
}

export const DEFAULT_TOKEN_LIFETIME_SECONDS = 7200;

export const tokensFromResponse = (data: Record<string, unknown>): OAuthTokens => {
    const accessToken = data.access_token;
    if (typeof accessToken !== 'string' || accessToken === '') {
        throw new OAuthProviderError('oauth_failed', 'Provider returned no access token');
    }
    const lifetime = Number(data.expires_in);
    const seconds =
        Number.isFinite(lifetime) && lifetime > 0 ? lifetime : DEFAULT_TOKEN_LIFETIME_SECONDS;
    const refresh = data.refresh_token;
    return {
        accessToken,
        refreshToken: typeof refresh === 'string' && refresh !== '' ? refresh : null,
        expiresAt: new Date(Date.now() + seconds * 1000),
        scope: typeof data.scope === 'string' ? data.scope : null,
    };
};

export const optionalString = (value: unknown): string | null =>
    typeof value === 'string' && value.trim() !== '' ? value : null;
