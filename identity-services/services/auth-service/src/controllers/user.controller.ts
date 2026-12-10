import { Request, Response } from 'express';
import { HttpError } from '@launchpad/common';
import { env } from '@/config/env';
import { UserFacadeService } from '@/service/user.facade.service';
import {
    clearOAuthStateCookie,
    generateOAuthState,
    isOAuthStateValid,
    readOAuthStateCookie,
    setOAuthStateCookie,
} from '@/utils/oauth-state';

const userService = new UserFacadeService();

export const LoginWithGitHub = async (req: Request, res: Response) => {
    const state = generateOAuthState();
    setOAuthStateCookie(req, res, state);
    const url = userService.getAuthUrl(state);
    return res.redirect(url);
};

// Every failure lands on the dashboard login page with a fixed code, never a raw error
// message (the frontend maps codes to copy in lib/login-error.ts).
export type OAuthErrorCode =
    'access_denied' | 'oauth_state' | 'oauth_missing_code' | 'account_conflict' | 'oauth_failed';

const redirectToLogin = (res: Response, code: OAuthErrorCode) =>
    res.redirect(`${env.FRONTEND_URL}/login?error=${code}`);

export const GitHubCallback = async (req: Request, res: Response) => {
    const code = req.query.code as string | undefined;
    const state = req.query.state as string | undefined;
    const cookieState = readOAuthStateCookie(req);

    // The state (and the cookie carrying its counterpart) is single-use: clear it before
    // doing anything else so a replayed callback URL can never validate twice.
    clearOAuthStateCookie(req, res);

    // The user pressed Cancel on GitHub's consent screen.
    if (req.query.error === 'access_denied') return redirectToLogin(res, 'access_denied');

    if (!isOAuthStateValid(state, cookieState)) return redirectToLogin(res, 'oauth_state');

    if (!code) return redirectToLogin(res, 'oauth_missing_code');

    try {
        const githubData = await userService.handleCallback({ code });
        const authResponse = await userService.upsertUser(githubData);

        // Tokens go in the fragment, not the query string: a fragment is never sent to
        // any server (this one included, on the next navigation) and never appears in
        // Referer headers or access logs the way a query string does.
        const tokenParams = new URLSearchParams({
            access_token: authResponse.accessToken,
            refresh_token: authResponse.refreshToken,
        });
        return res.redirect(`${env.FRONTEND_URL}/auth/callback#${tokenParams.toString()}`);
    } catch (err: unknown) {
        const conflict = err instanceof HttpError && err.statusCode === 409;
        return redirectToLogin(res, conflict ? 'account_conflict' : 'oauth_failed');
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
