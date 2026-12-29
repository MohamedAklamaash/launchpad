import { Router } from 'express';
import {
    LoginWithGitHub,
    GitHubCallback,
    GetCurrentUser,
    LoginWithGoogle,
    GoogleCallback,
} from '@/controllers/user.controller';

export const userRouter: Router = Router();

/**
 * @swagger
 * components:
 *   schemas:
 *     GitHubUser:
 *       type: object
 *       properties:
 *         id: { type: string }
 *         email: { type: string }
 *         user_name: { type: string }
 *         profile_url: { type: string }
 *         accessToken: { type: string }
 *         refreshToken: { type: string }
 *
 * /api/v1/user/login:
 *   get:
 *     summary: Initiate GitHub OAuth login (redirects to GitHub)
 *     description: >
 *       Generates a one-time, signed `state` value, binds it to the browser in a
 *       short-lived HttpOnly cookie, and includes it in the GitHub authorize URL
 *       (login-CSRF defense). Must be reached on the same origin the callback lands
 *       on (`GITHUB_REDIRECT_URI`), or the state cookie won't be present at /callback.
 *     tags: [GitHub OAuth]
 *     responses:
 *       302: { description: Redirect to GitHub authorization page, with a state cookie set }
 */
userRouter.get('/login', LoginWithGitHub);

/**
 * @swagger
 * /api/v1/user/callback:
 *   get:
 *     summary: GitHub OAuth callback — exchanges code for tokens and redirects to frontend
 *     description: >
 *       Requires `state` to match the state cookie set by /login (constant-time), be
 *       correctly signed, and be under 10 minutes old; the cookie is cleared on every
 *       call, so a state can only ever be presented once. No token exchange happens
 *       unless state validation passes.
 *     tags: [GitHub OAuth]
 *     parameters:
 *       - in: query
 *         name: code
 *         required: true
 *         schema: { type: string }
 *         description: Authorization code from GitHub
 *       - in: query
 *         name: state
 *         required: true
 *         schema: { type: string }
 *         description: Must match the state cookie set by /login
 *     responses:
 *       302:
 *         description: Redirects to frontend with access_token and refresh_token in the URL fragment (never the query string, so they aren't sent to any server or logged)
 *       400: { description: Missing code, or state missing/mismatched/expired/already used }
 */
userRouter.get('/callback', GitHubCallback);

/**
 * @swagger
 * /api/v1/user/me:
 *   get:
 *     summary: Get the currently authenticated user
 *     tags: [GitHub OAuth]
 *     security: [{ bearerAuth: [] }]
 *     responses:
 *       200:
 *         description: Current user profile
 *         content:
 *           application/json:
 *             schema: { $ref: '#/components/schemas/GitHubUser' }
 *       401: { description: No token or invalid token }
 */
userRouter.get('/me', GetCurrentUser);

/**
 * @swagger
 * /api/v1/user/google/login:
 *   get:
 *     summary: Initiate Google sign-in (redirects to Google)
 *     description: >
 *       OpenID Connect authorization-code flow with PKCE. Sets a signed, single-use `state`
 *       cookie and sends `state`, a nonce and an S256 code challenge to Google. Redirects
 *       to `/login?error=google_unavailable` when Google sign-in is off or not configured.
 *     tags: [Google OAuth]
 *     responses:
 *       302: { description: Redirect to Google, with a state cookie set }
 */
userRouter.get('/google/login', LoginWithGoogle);

/**
 * @swagger
 * /api/v1/user/google/callback:
 *   get:
 *     summary: Google sign-in callback
 *     description: >
 *       Checks `state` against the cookie, exchanges the code with the PKCE verifier, and
 *       verifies the ID token (RS256 signature from Google's JWKS, issuer, audience, expiry,
 *       nonce). Requires `email_verified=true`. Links to an existing account only by that
 *       verified email. Redirects to the frontend with tokens in the URL fragment, or to
 *       `/login?error=<code>`.
 *     tags: [Google OAuth]
 *     responses:
 *       302: { description: Redirect to the frontend }
 */
userRouter.get('/google/callback', GoogleCallback);
