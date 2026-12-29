import {
    ApiTokenError,
    DEFAULT_EXPIRY_DAYS,
    LAST_USED_WRITE_INTERVAL_MS,
    MAX_ACTIVE_TOKENS_PER_USER,
    SCOPE_RANK,
    type ApiTokenDeps,
    type RequestContext,
    type TokenClaims,
    type TokenCredential,
    type TokenRecord,
    type TokenScope,
} from './api-token.types';
import {
    displayPrefix,
    generateTokenSecret,
    hashesMatch,
    hashTokenSecret,
    looksLikeToken,
} from './token-secret';

export interface SessionCaller {
    sub: string;
    org_id?: string;
    account_id?: string;
}

export interface CreateTokenInput {
    name: string;
    scope: TokenScope;
    org_id?: string;
    expires_in_days?: number;
}

const DAY_MS = 24 * 60 * 60 * 1000;
const SAFE_IP = /^[0-9a-fA-F:.]{2,45}$/;

export const cleanIp = (raw: string | null | undefined): string | null => {
    const first = raw?.split(',')[0]?.trim();
    return first && SAFE_IP.test(first) ? first : null;
};

const verifiedAccountId = (credential: TokenCredential): string | null =>
    credential.email_verified_at !== null ? credential.account_id : null;

const invalid = () => new ApiTokenError(401, 'token_invalid', 'Invalid API token');

export const createApiTokenService = (deps: ApiTokenDeps) => {
    const { store, directory, limiter } = deps;

    const view = (record: TokenRecord, orgNames: Map<string, string>) => ({
        id: record.id,
        name: record.name,
        scope: record.scope,
        org_id: record.organization_id,
        org_name: record.organization_id ? (orgNames.get(record.organization_id) ?? null) : null,
        token_prefix: record.token_prefix,
        created_at: record.created_at,
        expires_at: record.expires_at,
        last_used_at: record.last_used_at,
        last_used_ip: record.last_used_ip,
        revoked_at: record.revoked_at,
    });

    const viewsFor = async (records: TokenRecord[]) => {
        const orgIds = [
            ...new Set(records.flatMap((r) => (r.organization_id ? [r.organization_id] : []))),
        ];
        const names = orgIds.length ? await directory.organizationNames(orgIds) : new Map();
        return records.map((record) => view(record, names));
    };

    const resolveOrganization = async (caller: SessionCaller, requested?: string) => {
        const credential = await directory.credential(caller.sub);
        if (!credential) throw new ApiTokenError(401, 'token_invalid', 'Unknown user');
        if (!deps.orgsEnabled) return null;
        const accountId = verifiedAccountId(credential);
        if (!accountId || caller.account_id !== accountId) {
            throw new ApiTokenError(
                403,
                'verified_account_required',
                'A verified account is required',
            );
        }
        const organizationId = requested ?? caller.org_id;
        if (!organizationId) {
            throw new ApiTokenError(422, 'organization_required', 'An organization is required');
        }
        const role = await directory.membershipRole(organizationId, accountId);
        if (!role) throw new ApiTokenError(404, 'organization_not_found', 'Organization not found');
        return organizationId;
    };

    const create = async (caller: SessionCaller, input: CreateTokenInput, ip: string | null) => {
        const organizationId = await resolveOrganization(caller, input.org_id);
        const now = deps.now();
        if ((await store.countActive(caller.sub, now)) >= MAX_ACTIVE_TOKENS_PER_USER) {
            throw new ApiTokenError(
                422,
                'too_many_tokens',
                `At most ${MAX_ACTIVE_TOKENS_PER_USER} active tokens; revoke one first`,
            );
        }
        const secret = generateTokenSecret();
        const days = input.expires_in_days ?? DEFAULT_EXPIRY_DAYS;
        const record = await store.insert({
            user_id: caller.sub,
            organization_id: organizationId,
            name: input.name,
            scope: input.scope,
            token_hash: hashTokenSecret(secret),
            token_prefix: displayPrefix(secret),
            expires_at: new Date(now.getTime() + days * DAY_MS),
        });
        await store.recordEvent({
            token_id: record.id,
            user_id: caller.sub,
            organization_id: organizationId,
            action: 'created',
            scope: record.scope,
            ip,
        });
        const [shown] = await viewsFor([record]);
        return { ...shown, token: secret };
    };

    const list = async (caller: SessionCaller) => viewsFor(await store.listForUser(caller.sub));

    const revoke = async (caller: SessionCaller, tokenId: string, ip: string | null) => {
        const record = await store.findForUser(tokenId, caller.sub);
        if (!record) throw new ApiTokenError(404, 'token_not_found', 'Token not found');
        if (record.revoked_at) return;
        await store.revoke(record.id, deps.now());
        await store.recordEvent({
            token_id: record.id,
            user_id: record.user_id,
            organization_id: record.organization_id,
            action: 'revoked',
            scope: record.scope,
            ip,
        });
    };

    const findUsable = async (secret: string): Promise<TokenRecord> => {
        if (!looksLikeToken(secret)) throw invalid();
        const hash = hashTokenSecret(secret);
        const record = await store.findByHash(hash);
        if (!record || !hashesMatch(record.token_hash, hash)) throw invalid();
        if (record.revoked_at)
            throw new ApiTokenError(401, 'token_revoked', 'This API token was revoked');
        if (record.expires_at.getTime() <= deps.now().getTime()) {
            throw new ApiTokenError(401, 'token_expired', 'This API token has expired');
        }
        return record;
    };

    const enforceRateLimit = async (record: TokenRecord) => {
        const verdict = await limiter.consume(record.id);
        if (!verdict.allowed) {
            throw new ApiTokenError(
                429,
                'rate_limited',
                'Too many requests for this API token',
                verdict.retryAfterSeconds,
            );
        }
    };

    const resolveActing = async (record: TokenRecord) => {
        const credential = await directory.credential(record.user_id);
        if (!credential)
            throw new ApiTokenError(401, 'token_revoked', 'The token owner no longer exists');
        if (!deps.orgsEnabled || !record.organization_id)
            return { credential, accountId: null, role: null };
        const accountId = verifiedAccountId(credential);
        const role = accountId
            ? await directory.membershipRole(record.organization_id, accountId)
            : null;
        if (!accountId || !role) {
            throw new ApiTokenError(
                401,
                'membership_removed',
                'The token owner is no longer a member of this organization',
            );
        }
        return { credential, accountId, role };
    };

    const requireScope = (record: TokenRecord, required: TokenScope) => {
        const held = SCOPE_RANK[record.scope as TokenScope] ?? 0;
        if (held < SCOPE_RANK[required]) {
            throw new ApiTokenError(
                403,
                'scope_insufficient',
                `This API token has the ${record.scope} scope; this action needs ${required}`,
            );
        }
    };

    const markUsed = async (record: TokenRecord, ctx: RequestContext) => {
        const now = deps.now();
        const last = record.last_used_at?.getTime() ?? 0;
        if (now.getTime() - last >= LAST_USED_WRITE_INTERVAL_MS) {
            await store.touch(record.id, now, ctx.ip);
        }
    };

    const authenticate = async (secret: string, required: TokenScope, ctx: RequestContext) => {
        const record = await findUsable(secret);
        await enforceRateLimit(record);
        const acting = await resolveActing(record);
        requireScope(record, required);
        await markUsed(record, ctx);
        return { record, ...acting };
    };

    const introspect = async (
        secret: string,
        required: TokenScope,
        ctx: RequestContext,
    ): Promise<TokenClaims> => {
        const { record, credential, accountId } = await authenticate(secret, required, ctx);
        if (required === 'deploy') {
            await store.recordEvent({
                token_id: record.id,
                user_id: record.user_id,
                organization_id: record.organization_id,
                action: 'deploy_used',
                scope: record.scope,
                method: ctx.method,
                path: ctx.path,
                ip: ctx.ip,
            });
        }
        return {
            sub: credential.id,
            email: credential.email,
            user_name: credential.user_name,
            role: credential.role,
            roles: credential.roles,
            ...(accountId && record.organization_id
                ? { org_id: record.organization_id, account_id: accountId }
                : {}),
            api_token: { id: record.id, scope: record.scope, name: record.name },
        };
    };

    const describeSelf = async (secret: string, ctx: RequestContext) => {
        const { record, credential, role } = await authenticate(secret, 'read', ctx);
        const names = record.organization_id
            ? await directory.organizationNames([record.organization_id])
            : new Map<string, string>();
        return {
            token: view(record, names),
            user: { id: credential.id, email: credential.email, user_name: credential.user_name },
            organization:
                record.organization_id && role
                    ? {
                          id: record.organization_id,
                          name: names.get(record.organization_id) ?? null,
                          role,
                      }
                    : null,
        };
    };

    return { create, list, revoke, introspect, describeSelf };
};

export type ApiTokenService = ReturnType<typeof createApiTokenService>;
