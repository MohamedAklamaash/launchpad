import type { AuthSourceConnection } from '@launchpad/common';
import type { InvitedUser, User } from '@/db';
import { PublishUserRegistered } from '@/messaging/producer/user-created.message';
import { sealSourceToken } from '@/utils/github-token-crypto';
import type { OAuthIdentity, OAuthProvider, OAuthTokens } from './provider';

export const buildSourceConnection = (
    provider: OAuthProvider,
    identity: OAuthIdentity,
    tokens: OAuthTokens,
): AuthSourceConnection => ({
    provider: provider.id,
    base_url: provider.connectionBaseUrl,
    account_label: (identity.username ?? identity.name ?? identity.email).slice(0, 255),
    sealed_token: sealSourceToken(provider.id, tokens.accessToken),
    sealed_refresh_token: tokens.refreshToken
        ? sealSourceToken(provider.id, tokens.refreshToken)
        : null,
    expires_at: tokens.expiresAt ? tokens.expiresAt.toISOString() : null,
    scope: tokens.scope,
});

export const publishSourceConnection = (
    row: User | InvitedUser,
    table: 'users' | 'invited_users',
    connection: AuthSourceConnection,
): void => {
    PublishUserRegistered({
        id: row.id,
        email: row.email,
        user_name: row.user_name,
        created_at: row.created_at,
        infra_id: table === 'users' ? (row as User).infra_id || [] : [],
        role: row.role,
        ...(table === 'invited_users' ? { roles: {} } : {}),
        updated_at: row.updated_at,
        metadata: row.metadata ?? {},
        invited_by: row.id,
        source_connections: [connection],
    });
};
