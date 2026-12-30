import { bitbucketProvider } from './providers/bitbucket';
import { gitlabProvider } from './providers/gitlab';
import type { OAuthProvider } from './provider';

const PROVIDERS: readonly OAuthProvider[] = [gitlabProvider, bitbucketProvider];

export const oauthProviderById = (id: string): OAuthProvider | undefined =>
    PROVIDERS.find((p) => p.id === id);

export const enabledOAuthProviders = (): OAuthProvider[] => PROVIDERS.filter((p) => p.enabled());

export const warnIfOAuthMisconfigured = (): void =>
    PROVIDERS.forEach((p) => p.warnIfMisconfigured());

export const oauthLoginPath = (id: string): string => `/api/user/oauth/${id}/login`;
