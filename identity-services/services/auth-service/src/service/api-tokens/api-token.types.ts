export const TOKEN_SCOPES = ['read', 'deploy'] as const;
export type TokenScope = (typeof TOKEN_SCOPES)[number];

export const SCOPE_RANK: Record<TokenScope, number> = { read: 1, deploy: 2 };

export const DEFAULT_EXPIRY_DAYS = 90;
export const MAX_EXPIRY_DAYS = 365;
export const MAX_ACTIVE_TOKENS_PER_USER = 20;
export const LAST_USED_WRITE_INTERVAL_MS = 60_000;

export interface TokenRecord {
    id: string;
    user_id: string;
    organization_id: string | null;
    name: string;
    scope: string;
    token_hash: string;
    token_prefix: string;
    created_at: Date;
    expires_at: Date;
    last_used_at: Date | null;
    last_used_ip: string | null;
    revoked_at: Date | null;
}

export type NewTokenRecord = Pick<
    TokenRecord,
    'user_id' | 'organization_id' | 'name' | 'scope' | 'token_hash' | 'token_prefix' | 'expires_at'
>;

export interface TokenEvent {
    token_id: string;
    user_id: string;
    organization_id: string | null;
    action: 'created' | 'revoked' | 'deploy_used';
    scope: string;
    method?: string | null;
    path?: string | null;
    ip?: string | null;
}

export interface ApiTokenStore {
    insert(row: NewTokenRecord): Promise<TokenRecord>;
    listForUser(userId: string): Promise<TokenRecord[]>;
    findByHash(hash: string): Promise<TokenRecord | null>;
    findForUser(id: string, userId: string): Promise<TokenRecord | null>;
    countActive(userId: string, now: Date): Promise<number>;
    revoke(id: string, at: Date): Promise<void>;
    touch(id: string, at: Date, ip: string | null): Promise<void>;
    recordEvent(event: TokenEvent): Promise<void>;
}

export interface TokenCredential {
    id: string;
    email: string;
    user_name: string;
    role: string;
    roles?: Record<string, string>;
    account_id: string | null;
    email_verified_at?: Date | null;
}

export interface TokenDirectory {
    credential(userId: string): Promise<TokenCredential | null>;
    membershipRole(organizationId: string, accountId: string): Promise<string | null>;
    organizationNames(ids: string[]): Promise<Map<string, string>>;
}

export interface TokenRateLimiter {
    consume(tokenId: string): Promise<{ allowed: boolean; retryAfterSeconds: number }>;
}

export interface ApiTokenDeps {
    store: ApiTokenStore;
    directory: TokenDirectory;
    limiter: TokenRateLimiter;
    orgsEnabled: boolean;
    now: () => Date;
}

export class ApiTokenError extends Error {
    constructor(
        public readonly statusCode: number,
        public readonly code: string,
        message: string,
        public readonly retryAfterSeconds?: number,
    ) {
        super(message);
        this.name = 'ApiTokenError';
    }
}

export interface TokenClaims {
    sub: string;
    email: string;
    user_name: string;
    role: string;
    roles?: Record<string, string>;
    org_id?: string;
    account_id?: string;
    api_token: { id: string; scope: string; name: string };
}

export interface RequestContext {
    ip: string | null;
    method: string | null;
    path: string | null;
}
