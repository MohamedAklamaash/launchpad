import type { Request, Response } from 'express';
import { env } from '@/config/env';
import { logger } from '@/utils/logger';
import {
    claimLinkTicket,
    oauthErrorCodeFor,
    redirectToLogin,
    redirectWithTokens,
    sessionSubject,
} from '@/controllers/user.controller';
import { GoogleSignInService } from '@/service/google/google-signin.service';
import { OAuthLinkError, OAuthLinkService } from '@/service/oauth/oauth-link.service';
import { OAuthProviderError, type OAuthProvider } from '@/service/oauth/provider';
import { oauthProviderById } from '@/service/oauth/registry';
import { buildSourceConnection, publishSourceConnection } from '@/service/oauth/source-connection';
import {
    clearOAuthStateCookie,
    generateLinkState,
    generateOAuthState,
    isLinkStateValid,
    isLinkTicketFresh,
    isOAuthStateValid,
    linkStateSubject,
    readOAuthStateCookie,
    setOAuthStateCookie,
} from '@/utils/oauth-state';

const linkService = new OAuthLinkService();
const signInServices = new Map<string, GoogleSignInService>();

const signInServiceFor = (provider: OAuthProvider): GoogleSignInService => {
    let service = signInServices.get(provider.id);
    if (!service) {
        service = new GoogleSignInService(provider.id, provider.label);
        signInServices.set(provider.id, service);
    }
    return service;
};

const activeProvider = (req: Request): OAuthProvider | null => {
    const provider = oauthProviderById(String(req.params.provider));
    return provider?.enabled() ? provider : null;
};

const settingsRedirect = (res: Response, outcome: string, provider: OAuthProvider) => {
    const param =
        outcome === 'linked'
            ? `source_linked=${provider.id}`
            : `source_error=${encodeURIComponent(outcome)}&source_provider=${provider.id}`;
    return res.redirect(`${env.FRONTEND_URL}/dashboard/settings?${param}`);
};

export const OAuthLogin = (req: Request, res: Response) => {
    const provider = activeProvider(req);
    if (!provider) return redirectToLogin(res, 'oauth_unavailable');
    try {
        const state = generateOAuthState();
        const url = provider.authorizeUrl(state);
        setOAuthStateCookie(req, res, state, provider.stateCookie);
        return res.redirect(url);
    } catch (err: unknown) {
        logger.error({ err }, 'Could not start OAuth sign-in');
        return redirectToLogin(res, 'oauth_unavailable');
    }
};

const completeSignIn = async (
    provider: OAuthProvider,
    code: string,
    state: string,
    res: Response,
) => {
    const tokens = await provider.exchangeCode(code, state);
    const identity = await provider.fetchIdentity(tokens.accessToken);
    const signedIn = await signInServiceFor(provider).signInResolved(identity);
    publishSourceConnection(
        signedIn.row,
        signedIn.table,
        buildSourceConnection(provider, identity, tokens),
    );
    return redirectWithTokens(res, signedIn.response);
};

const completeLink = async (
    provider: OAuthProvider,
    code: string,
    state: string,
    res: Response,
) => {
    const tokens = await provider.exchangeCode(code, state);
    const identity = await provider.fetchIdentity(tokens.accessToken);
    await linkService.link(linkStateSubject(state)!, provider, identity, tokens);
    return settingsRedirect(res, 'linked', provider);
};

export const OAuthCallback = async (req: Request, res: Response) => {
    const provider = oauthProviderById(String(req.params.provider));
    if (!provider) return redirectToLogin(res, 'oauth_unavailable');
    const code = req.query.code as string | undefined;
    const state = req.query.state as string | undefined;
    const cookieState = readOAuthStateCookie(req, provider.stateCookie);
    clearOAuthStateCookie(req, res, provider.stateCookie);

    const linking = linkStateSubject(state) !== null;
    const fail = (outcome: string) =>
        linking ? settingsRedirect(res, outcome, provider) : redirectToLogin(res, outcome as never);

    if (req.query.error === 'access_denied') return fail('access_denied');
    if (!provider.enabled()) return fail('oauth_unavailable');
    const stateOk = linking
        ? isLinkStateValid(state, cookieState)
        : isOAuthStateValid(state, cookieState);
    if (!state || !stateOk) return fail('oauth_state');
    if (!code) return fail('oauth_missing_code');

    try {
        return linking
            ? await completeLink(provider, code, state, res)
            : await completeSignIn(provider, code, state, res);
    } catch (err: unknown) {
        if (err instanceof OAuthLinkError) return fail(err.code);
        if (!(err instanceof OAuthProviderError)) logger.error({ err }, 'OAuth callback failed');
        return fail(oauthErrorCodeFor(err));
    }
};

export const StartOAuthLink = (req: Request, res: Response) => {
    const provider = activeProvider(req);
    if (!provider) return res.status(404).json({ error: 'This sign-in method is not available' });
    const subject = sessionSubject(req);
    if (!subject) return res.status(401).json({ error: `Sign in to connect ${provider.label}` });
    const origin = new URL(provider.redirectUri).origin;
    const ticket = encodeURIComponent(generateLinkState(subject));
    return res
        .status(200)
        .json({ url: `${origin}/api/user/oauth/${provider.id}/link/start?ticket=${ticket}` });
};

export const OAuthLinkRedirect = async (req: Request, res: Response) => {
    const provider = activeProvider(req);
    if (!provider) return redirectToLogin(res, 'oauth_unavailable');
    const ticket = req.query.ticket as string | undefined;
    if (!ticket || !linkStateSubject(ticket) || !isLinkTicketFresh(ticket)) {
        return settingsRedirect(res, 'oauth_state', provider);
    }
    if (!(await claimLinkTicket(ticket))) return settingsRedirect(res, 'oauth_state', provider);
    setOAuthStateCookie(req, res, ticket, provider.stateCookie);
    return res.redirect(provider.authorizeUrl(ticket));
};

export const RefreshOAuthToken = async (req: Request, res: Response) => {
    const provider = activeProvider(req);
    if (!provider) return res.status(404).json({ code: 'oauth_unavailable' });
    const refreshToken = (req.body as { refresh_token?: unknown } | undefined)?.refresh_token;
    if (typeof refreshToken !== 'string' || refreshToken === '') {
        return res.status(400).json({ code: 'refresh_token_required' });
    }
    try {
        const tokens = await provider.refresh(refreshToken);
        return res.status(200).json({
            access_token: tokens.accessToken,
            refresh_token: tokens.refreshToken,
            expires_at: tokens.expiresAt ? tokens.expiresAt.toISOString() : null,
            scope: tokens.scope,
        });
    } catch (err: unknown) {
        if (err instanceof OAuthProviderError && err.code === 'oauth_refresh_rejected') {
            return res.status(400).json({ code: 'refresh_rejected' });
        }
        logger.warn({ provider: provider.id }, 'OAuth token refresh unavailable');
        return res.status(503).json({ code: 'oauth_unavailable' });
    }
};
