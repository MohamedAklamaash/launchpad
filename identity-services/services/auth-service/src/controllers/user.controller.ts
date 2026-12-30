import { Request, Response } from 'express';
import { HttpError } from '@launchpad/common';
import { env } from '@/config/env';
import { logger } from '@/utils/logger';
import { UserFacadeService } from '@/service/user.facade.service';
import {
    GithubLinkError,
    GithubLinkService,
    githubLinkRedirectUri,
} from '@/service/github-link.service';
import { verifySessionToken } from '@/utils/handle-token';
import { claimOnce } from '@/utils/single-use';
import { GoogleSignInService } from '@/service/google/google-signin.service';
import {
    GoogleSignInError,
    buildGoogleAuthUrl,
    completeGoogleCode,
    googleSignInConfigured,
} from '@/service/google/google-oidc.service';
import { OAuthProviderError } from '@/service/oauth/provider';
import {
    GITHUB_LINK_STATE_COOKIE,
    GOOGLE_STATE_COOKIE,
    clearOAuthStateCookie,
    generateLinkState,
    generateOAuthState,
    isLinkStateValid,
    isLinkTicketFresh,
    linkStateNonce,
    isOAuthStateValid,
    linkStateSubject,
    readOAuthStateCookie,
    setOAuthStateCookie,
} from '@/utils/oauth-state';

const LINK_TICKET_CLAIM_TTL_SECONDS = 10 * 60;

const userService = new UserFacadeService();
const googleService = new GoogleSignInService();
const githubLinkService = new GithubLinkService();

export const redirectWithTokens = (
    res: Response,
    tokens: { accessToken: string; refreshToken: string },
) => {
    const tokenParams = new URLSearchParams({
        access_token: tokens.accessToken,
        refresh_token: tokens.refreshToken,
    });
    return res.redirect(`${env.FRONTEND_URL}/auth/callback#${tokenParams.toString()}`);
};

export const LoginWithGitHub = async (req: Request, res: Response) => {
    const state = generateOAuthState();
    setOAuthStateCookie(req, res, state);
    const url = userService.getAuthUrl(state);
    return res.redirect(url);
};

export type OAuthErrorCode =
    | 'access_denied'
    | 'oauth_state'
    | 'oauth_missing_code'
    | 'account_conflict'
    | 'account_exists'
    | 'oauth_failed'
    | 'google_email_unverified'
    | 'google_unavailable'
    | 'oauth_unavailable'
    | 'oauth_email_unverified';

export const redirectToLogin = (res: Response, code: OAuthErrorCode) =>
    res.redirect(`${env.FRONTEND_URL}/login?error=${code}`);

export const oauthErrorCodeFor = (err: unknown): OAuthErrorCode => {
    if (err instanceof GoogleSignInError) return err.code;
    if (err instanceof OAuthProviderError) {
        return err.code === 'oauth_unavailable' || err.code === 'oauth_email_unverified'
            ? err.code
            : 'oauth_failed';
    }
    if (!(err instanceof HttpError) || err.statusCode !== 409) return 'oauth_failed';
    return err.details?.code === 'account_exists' ? 'account_exists' : 'account_conflict';
};

export const GitHubCallback = async (req: Request, res: Response) => {
    const code = req.query.code as string | undefined;
    const state = req.query.state as string | undefined;
    const cookieState = readOAuthStateCookie(req);

    clearOAuthStateCookie(req, res);

    if (req.query.error === 'access_denied') return redirectToLogin(res, 'access_denied');

    if (!isOAuthStateValid(state, cookieState)) return redirectToLogin(res, 'oauth_state');

    if (!code) return redirectToLogin(res, 'oauth_missing_code');

    try {
        const githubData = await userService.handleCallback({ code });
        const authResponse = await userService.upsertUser(githubData);

        return redirectWithTokens(res, authResponse);
    } catch (err: unknown) {
        return redirectToLogin(res, oauthErrorCodeFor(err));
    }
};

export const GetCurrentUser = async (req: Request, res: Response) => {
    try {
        const token = req.headers.authorization?.replace('Bearer ', '');
        if (!token) {
            return res.status(401).json({ error: 'No token provided' });
        }

        const user = await userService.getUserFromToken(token);
        return res.status(200).json(user);
    } catch (err: unknown) {
        if (err instanceof Error) {
            return res.status(401).json({ error: err.message || 'Invalid token' });
        }
        return res.status(401).json({ error: 'Invalid token' });
    }
};

export const LoginWithGoogle = async (req: Request, res: Response) => {
    if (!googleSignInConfigured()) return redirectToLogin(res, 'google_unavailable');
    try {
        const state = generateOAuthState();
        const url = await buildGoogleAuthUrl(state);
        setOAuthStateCookie(req, res, state, GOOGLE_STATE_COOKIE);
        return res.redirect(url);
    } catch (err: unknown) {
        logger.error({ err }, 'Could not start Google sign-in');
        return redirectToLogin(res, 'google_unavailable');
    }
};

export const GoogleCallback = async (req: Request, res: Response) => {
    const code = req.query.code as string | undefined;
    const state = req.query.state as string | undefined;
    const cookieState = readOAuthStateCookie(req, GOOGLE_STATE_COOKIE);

    clearOAuthStateCookie(req, res, GOOGLE_STATE_COOKIE);

    if (req.query.error === 'access_denied') return redirectToLogin(res, 'access_denied');
    if (!googleSignInConfigured()) return redirectToLogin(res, 'google_unavailable');
    if (!state || !isOAuthStateValid(state, cookieState))
        return redirectToLogin(res, 'oauth_state');
    if (!code) return redirectToLogin(res, 'oauth_missing_code');

    try {
        const identity = await completeGoogleCode(code, state);
        return redirectWithTokens(res, await googleService.signIn(identity));
    } catch (err: unknown) {
        if (!(err instanceof GoogleSignInError)) {
            logger.error({ err }, 'Google sign-in failed');
        }
        return redirectToLogin(res, oauthErrorCodeFor(err));
    }
};

export type GithubLinkOutcome = 'linked' | OAuthErrorCode | GithubLinkError['code'];

const settingsRedirect = (res: Response, outcome: GithubLinkOutcome) => {
    const param = outcome === 'linked' ? 'github=linked' : `github_error=${outcome}`;
    return res.redirect(`${env.FRONTEND_URL}/dashboard/settings?${param}`);
};

export const sessionSubject = (req: Request): string | null => {
    const token = req.headers.authorization?.replace('Bearer ', '');
    if (!token) return null;
    try {
        return verifySessionToken(token).sub;
    } catch {
        return null;
    }
};

export const StartGitHubLink = async (req: Request, res: Response) => {
    const subject = sessionSubject(req);
    if (!subject) return res.status(401).json({ error: 'Sign in to connect GitHub' });
    const origin = new URL(env.GITHUB_REDIRECT_URI).origin;
    const ticket = encodeURIComponent(generateLinkState(subject));
    return res.status(200).json({ url: `${origin}/api/user/github/link/start?ticket=${ticket}` });
};

export const claimLinkTicket = async (ticket: string): Promise<boolean> => {
    try {
        return await claimOnce(
            `github-link-ticket:${linkStateNonce(ticket)}`,
            LINK_TICKET_CLAIM_TTL_SECONDS,
        );
    } catch (err: unknown) {
        logger.error({ err }, 'Could not record a GitHub link ticket');
        return false;
    }
};

export const GitHubLinkRedirect = async (req: Request, res: Response) => {
    const ticket = req.query.ticket as string | undefined;
    if (!ticket || !linkStateSubject(ticket) || !isLinkTicketFresh(ticket)) {
        return settingsRedirect(res, 'oauth_state');
    }
    if (!(await claimLinkTicket(ticket))) return settingsRedirect(res, 'oauth_state');
    setOAuthStateCookie(req, res, ticket, GITHUB_LINK_STATE_COOKIE);
    return res.redirect(userService.getAuthUrl(ticket, githubLinkRedirectUri()));
};

export const GitHubLinkCallback = async (req: Request, res: Response) => {
    const code = req.query.code as string | undefined;
    const state = req.query.state as string | undefined;
    const cookieState = readOAuthStateCookie(req, GITHUB_LINK_STATE_COOKIE);

    clearOAuthStateCookie(req, res, GITHUB_LINK_STATE_COOKIE);

    if (req.query.error === 'access_denied') return settingsRedirect(res, 'access_denied');
    if (!isLinkStateValid(state, cookieState)) return settingsRedirect(res, 'oauth_state');
    if (!code) return settingsRedirect(res, 'oauth_missing_code');

    try {
        const github = await userService.handleCallback({
            code,
            redirectUri: githubLinkRedirectUri(),
        });
        await githubLinkService.link(linkStateSubject(state)!, github);
        return settingsRedirect(res, 'linked');
    } catch (err: unknown) {
        if (err instanceof GithubLinkError) return settingsRedirect(res, err.code);
        logger.error({ err }, 'Could not link GitHub');
        return settingsRedirect(res, 'oauth_failed');
    }
};

export const DisconnectGitHub = async (req: Request, res: Response) => {
    const subject = sessionSubject(req);
    if (!subject) return res.status(401).json({ error: 'Sign in to disconnect GitHub' });
    try {
        await githubLinkService.unlink(subject);
        return res.status(204).end();
    } catch (err: unknown) {
        if (err instanceof GithubLinkError) return res.status(404).json({ error: err.message });
        logger.error({ err }, 'Could not disconnect GitHub');
        return res.status(500).json({ error: 'Could not disconnect GitHub' });
    }
};
