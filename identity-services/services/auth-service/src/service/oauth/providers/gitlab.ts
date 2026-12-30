import crypto from 'node:crypto';
import { env } from '@/config/env';
import { logger } from '@/utils/logger';
import { deriveFromState } from '@/utils/oauth-state';
import { safeJson } from '@/utils/safe-fetch';
import {
    OAuthProviderError,
    optionalString,
    tokensFromResponse,
    type OAuthIdentity,
    type OAuthProvider,
    type OAuthTokens,
} from '../provider';

const SCOPES = 'read_user api';

interface GitlabUser {
    id?: number | string;
    username?: string;
    name?: string;
    email?: string;
    avatar_url?: string;
    confirmed_at?: string | null;
}

interface GitlabEmail {
    email?: string;
    confirmed_at?: string | null;
}

export const normalizeGitlabBaseUrl = (raw: string): string => {
    const url = new URL(raw);
    const defaultPort = url.protocol === 'https:' ? '443' : '80';
    const port = url.port && url.port !== defaultPort ? `:${url.port}` : '';
    return `${url.protocol}//${url.hostname.toLowerCase()}${port}`;
};

const base = (): string => normalizeGitlabBaseUrl(env.GITLAB_BASE_URL);

const configured = (): boolean =>
    env.GITLAB_SIGNIN_ENABLED && Boolean(env.GITLAB_CLIENT_ID) && Boolean(env.GITLAB_CLIENT_SECRET);

const credentials = (): { id: string; secret: string } => {
    if (!configured() || !env.GITLAB_CLIENT_ID || !env.GITLAB_CLIENT_SECRET) {
        throw new OAuthProviderError('oauth_unavailable', 'GitLab sign-in is not configured');
    }
    return { id: env.GITLAB_CLIENT_ID, secret: env.GITLAB_CLIENT_SECRET };
};

const bearer = (token: string) => ({ authorization: `Bearer ${token}` });

const tokenRequest = async (form: Record<string, string>): Promise<OAuthTokens> => {
    try {
        const data = await safeJson<Record<string, unknown>>({
            method: 'POST',
            url: `${base()}/oauth/token`,
            form,
        });
        return tokensFromResponse(data);
    } catch (error) {
        if (error instanceof OAuthProviderError) throw error;
        logger.warn({ reason: (error as Error).message }, 'GitLab token request failed');
        throw new OAuthProviderError('oauth_failed', 'GitLab token request failed');
    }
};

const isVerified = (user: GitlabUser, emails: GitlabEmail[], email: string): boolean => {
    const wanted = email.toLowerCase();
    const listed = emails.some((e) => e.email?.toLowerCase() === wanted && Boolean(e.confirmed_at));
    return listed || (user.email?.toLowerCase() === wanted && Boolean(user.confirmed_at));
};

export const gitlabProvider: OAuthProvider = {
    id: 'gitlab',
    label: 'GitLab',
    stateCookie: 'gitlab_oauth_state',
    get connectionBaseUrl() {
        return base();
    },
    get redirectUri() {
        return env.GITLAB_REDIRECT_URI;
    },
    enabled: configured,
    warnIfMisconfigured() {
        if (env.GITLAB_SIGNIN_ENABLED && !configured()) {
            logger.error(
                'GITLAB_SIGNIN_ENABLED is on but GITLAB_CLIENT_ID or GITLAB_CLIENT_SECRET is not set: GitLab sign-in stays off until both are set',
            );
        }
    },
    authorizeUrl(state) {
        const { id } = credentials();
        const challenge = crypto
            .createHash('sha256')
            .update(deriveFromState(state, 'pkce-verifier'))
            .digest('base64url');
        const params = new URLSearchParams({
            client_id: id,
            redirect_uri: env.GITLAB_REDIRECT_URI,
            response_type: 'code',
            scope: SCOPES,
            state,
            code_challenge: challenge,
            code_challenge_method: 'S256',
        });
        return `${base()}/oauth/authorize?${params.toString()}`;
    },
    exchangeCode(code, state) {
        const { id, secret } = credentials();
        return tokenRequest({
            grant_type: 'authorization_code',
            code,
            client_id: id,
            client_secret: secret,
            redirect_uri: env.GITLAB_REDIRECT_URI,
            code_verifier: deriveFromState(state, 'pkce-verifier'),
        });
    },
    async refresh(refreshToken) {
        const { id, secret } = credentials();
        try {
            return await tokenRequest({
                grant_type: 'refresh_token',
                refresh_token: refreshToken,
                client_id: id,
                client_secret: secret,
                redirect_uri: env.GITLAB_REDIRECT_URI,
            });
        } catch (error) {
            const code = (error as OAuthProviderError).code;
            throw new OAuthProviderError(
                code === 'oauth_unavailable' ? code : 'oauth_refresh_rejected',
                'GitLab refused the refresh token',
            );
        }
    },
    async fetchIdentity(accessToken): Promise<OAuthIdentity> {
        try {
            const user = await safeJson<GitlabUser>({
                method: 'GET',
                url: `${base()}/api/v4/user`,
                headers: bearer(accessToken),
            });
            const emails = await safeJson<GitlabEmail[]>({
                method: 'GET',
                url: `${base()}/api/v4/user/emails`,
                headers: bearer(accessToken),
            }).catch(() => [] as GitlabEmail[]);
            const email = optionalString(user.email);
            if (user.id === undefined || !email) {
                throw new OAuthProviderError('oauth_failed', 'GitLab returned no id or email');
            }
            if (!isVerified(user, Array.isArray(emails) ? emails : [], email)) {
                throw new OAuthProviderError(
                    'oauth_email_unverified',
                    'GitLab email is not confirmed',
                );
            }
            return {
                sub: String(user.id),
                email,
                name: optionalString(user.name),
                picture: null,
                username: optionalString(user.username),
            };
        } catch (error) {
            if (error instanceof OAuthProviderError) throw error;
            logger.warn({ reason: (error as Error).message }, 'GitLab profile request failed');
            throw new OAuthProviderError('oauth_failed', 'GitLab profile request failed');
        }
    },
};
