import { Request, Response } from 'express';
import { HttpError } from '@launchpad/common';
import { env } from '@/config/env';
import { logger } from '@/utils/logger';
import { UserFacadeService } from '@/service/user.facade.service';
import { GoogleSignInService } from '@/service/google/google-signin.service';
import {
    GoogleSignInError,
    buildGoogleAuthUrl,
    completeGoogleCode,
    googleSignInConfigured,
} from '@/service/google/google-oidc.service';
import {
    GOOGLE_STATE_COOKIE,
    clearOAuthStateCookie,
    generateOAuthState,
    isOAuthStateValid,
    readOAuthStateCookie,
    setOAuthStateCookie,
} from '@/utils/oauth-state';

const userService = new UserFacadeService();
const googleService = new GoogleSignInService();

const redirectWithTokens = (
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
    | 'google_unavailable';

const redirectToLogin = (res: Response, code: OAuthErrorCode) =>
    res.redirect(`${env.FRONTEND_URL}/login?error=${code}`);

const oauthErrorCodeFor = (err: unknown): OAuthErrorCode => {
    if (err instanceof GoogleSignInError) return err.code;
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
