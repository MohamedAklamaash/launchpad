import { env } from '@/config/env';
import { logger } from '@/utils/logger';
import { safeJson } from '@/utils/safe-fetch';
import {
    OAuthProviderError,
    optionalString,
    tokensFromResponse,
    type OAuthIdentity,
    type OAuthProvider,
    type OAuthTokens,
} from '../provider';

interface BitbucketUser {
    uuid?: string;
    account_id?: string;
    nickname?: string;
    display_name?: string;
}

interface BitbucketEmails {
    values?: { email?: string; is_primary?: boolean; is_confirmed?: boolean }[];
}

const configured = (): boolean =>
    env.BITBUCKET_SIGNIN_ENABLED &&
    Boolean(env.BITBUCKET_CLIENT_ID) &&
    Boolean(env.BITBUCKET_CLIENT_SECRET);

const credentials = (): { id: string; secret: string } => {
    if (!configured() || !env.BITBUCKET_CLIENT_ID || !env.BITBUCKET_CLIENT_SECRET) {
        throw new OAuthProviderError('oauth_unavailable', 'Bitbucket sign-in is not configured');
    }
    return { id: env.BITBUCKET_CLIENT_ID, secret: env.BITBUCKET_CLIENT_SECRET };
};

const bearer = (token: string) => ({ authorization: `Bearer ${token}` });

const basic = (id: string, secret: string) => ({
    authorization: `Basic ${Buffer.from(`${id}:${secret}`).toString('base64')}`,
});

const tokenRequest = async (form: Record<string, string>): Promise<OAuthTokens> => {
    const { id, secret } = credentials();
    try {
        const data = await safeJson<Record<string, unknown>>({
            method: 'POST',
            url: `${env.BITBUCKET_WEB_URL}/site/oauth2/access_token`,
            headers: basic(id, secret),
            form,
        });
        return tokensFromResponse(data);
    } catch (error) {
        if (error instanceof OAuthProviderError) throw error;
        logger.warn({ reason: (error as Error).message }, 'Bitbucket token request failed');
        throw new OAuthProviderError('oauth_failed', 'Bitbucket token request failed');
    }
};

export const bitbucketProvider: OAuthProvider = {
    id: 'bitbucket',
    label: 'Bitbucket',
    stateCookie: 'bitbucket_oauth_state',
    get connectionBaseUrl() {
        return env.BITBUCKET_WEB_URL;
    },
    get redirectUri() {
        return env.BITBUCKET_REDIRECT_URI;
    },
    enabled: configured,
    warnIfMisconfigured() {
        if (env.BITBUCKET_SIGNIN_ENABLED && !configured()) {
            logger.error(
                'BITBUCKET_SIGNIN_ENABLED is on but BITBUCKET_CLIENT_ID or BITBUCKET_CLIENT_SECRET is not set: Bitbucket sign-in stays off until both are set',
            );
        }
    },
    authorizeUrl(state) {
        const { id } = credentials();
        const params = new URLSearchParams({
            client_id: id,
            response_type: 'code',
            state,
            redirect_uri: env.BITBUCKET_REDIRECT_URI,
        });
        return `${env.BITBUCKET_WEB_URL}/site/oauth2/authorize?${params.toString()}`;
    },
    exchangeCode(code) {
        return tokenRequest({
            grant_type: 'authorization_code',
            code,
            redirect_uri: env.BITBUCKET_REDIRECT_URI,
        });
    },
    async refresh(refreshToken) {
        try {
            return await tokenRequest({ grant_type: 'refresh_token', refresh_token: refreshToken });
        } catch (error) {
            const code = (error as OAuthProviderError).code;
            throw new OAuthProviderError(
                code === 'oauth_unavailable' ? code : 'oauth_refresh_rejected',
                'Bitbucket refused the refresh token',
            );
        }
    },
    async fetchIdentity(accessToken): Promise<OAuthIdentity> {
        try {
            const user = await safeJson<BitbucketUser>({
                method: 'GET',
                url: `${env.BITBUCKET_API_URL}/user`,
                headers: bearer(accessToken),
            });
            const emails = await safeJson<BitbucketEmails>({
                method: 'GET',
                url: `${env.BITBUCKET_API_URL}/user/emails`,
                headers: bearer(accessToken),
            });
            const sub = optionalString(user.uuid) ?? optionalString(user.account_id);
            const primary = (emails.values ?? []).find((e) => e.is_primary);
            const email = optionalString(primary?.email);
            if (!sub || !email) {
                throw new OAuthProviderError('oauth_failed', 'Bitbucket returned no id or email');
            }
            if (primary?.is_confirmed !== true) {
                throw new OAuthProviderError(
                    'oauth_email_unverified',
                    'Bitbucket email is not confirmed',
                );
            }
            return {
                sub,
                email,
                name: optionalString(user.display_name),
                picture: null,
                username: optionalString(user.nickname) ?? optionalString(user.display_name),
            };
        } catch (error) {
            if (error instanceof OAuthProviderError) throw error;
            logger.warn({ reason: (error as Error).message }, 'Bitbucket profile request failed');
            throw new OAuthProviderError('oauth_failed', 'Bitbucket profile request failed');
        }
    },
};
