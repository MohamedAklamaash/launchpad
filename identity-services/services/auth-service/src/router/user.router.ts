import { Router } from 'express';
import {
    LoginWithGitHub,
    GitHubCallback,
    GetCurrentUser,
    LoginWithGoogle,
    GoogleCallback,
    StartGitHubLink,
    GitHubLinkRedirect,
    GitHubLinkCallback,
    DisconnectGitHub,
} from '@/controllers/user.controller';
import {
    OAuthCallback,
    OAuthLinkRedirect,
    OAuthLogin,
    RefreshOAuthToken,
    StartOAuthLink,
} from '@/controllers/oauth.controller';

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

/**
 * @swagger
 * /api/v1/user/github/link:
 *   post:
 *     summary: Start connecting GitHub to the signed-in account
 *     description: >
 *       Session JWT only. Returns a short-lived URL on this host that sets the state cookie and
 *       sends the browser to GitHub. The account row is named by the signed state, never by email.
 *     tags: [GitHub OAuth]
 *     responses:
 *       200: { description: "{ url }" }
 *       401: { description: Not signed in }
 *   delete:
 *     summary: Forget the stored GitHub token for the signed-in account
 *     tags: [GitHub OAuth]
 *     responses:
 *       204: { description: Disconnected }
 *       401: { description: Not signed in }
 */
userRouter.post('/github/link', StartGitHubLink);
userRouter.delete('/github/link', DisconnectGitHub);

/**
 * @swagger
 * /api/v1/user/github/link/start:
 *   get:
 *     summary: Browser hop that sets the link state cookie and redirects to GitHub
 *     tags: [GitHub OAuth]
 *     parameters:
 *       - { in: query, name: ticket, required: true, schema: { type: string } }
 *     responses:
 *       302: { description: Redirect to GitHub }
 */
userRouter.get('/github/link/start', GitHubLinkRedirect);

/**
 * @swagger
 * /api/v1/user/callback/link:
 *   get:
 *     summary: GitHub callback for connecting GitHub to an already signed-in account
 *     description: >
 *       A path under the registered OAuth callback, so the GitHub app needs no second URL. Needs the
 *       state cookie set by the link start; attaches the GitHub identity and token to the account
 *       named by the signed state, then redirects to Settings.
 *     tags: [GitHub OAuth]
 *     responses:
 *       302: { description: Redirect to the dashboard settings page }
 */
userRouter.get('/callback/link', GitHubLinkCallback);

/**
 * @swagger
 * /api/v1/user/oauth/{provider}/login:
 *   get:
 *     summary: Initiate sign-in with a registry provider (GitLab, Bitbucket)
 *     description: >
 *       Sets a signed, single-use `state` cookie and redirects to the provider. GitLab also gets an
 *       S256 PKCE challenge. Redirects to `/login?error=oauth_unavailable` when the provider is off
 *       or unknown.
 *     tags: [OAuth providers]
 *     parameters:
 *       - { in: path, name: provider, required: true, schema: { type: string } }
 *     responses:
 *       302: { description: Redirect to the provider, with a state cookie set }
 */
userRouter.get('/oauth/:provider/login', OAuthLogin);

/**
 * @swagger
 * /api/v1/user/oauth/{provider}/callback:
 *   get:
 *     summary: Callback for sign-in and for connecting a provider to a signed-in account
 *     description: >
 *       One redirect URI serves both. A plain state is a sign-in; a state signed with the account
 *       it was issued for (from `link/start`) connects the provider to that account and redirects to
 *       Settings. Verified email only; links to an existing account only by that verified email.
 *     tags: [OAuth providers]
 *     responses:
 *       302: { description: Redirect to the frontend }
 */
userRouter.get('/oauth/:provider/callback', OAuthCallback);

/**
 * @swagger
 * /api/v1/user/oauth/{provider}/link:
 *   post:
 *     summary: Start connecting a registry provider to the signed-in account
 *     description: Session JWT only. Returns `{url}`, a short-lived address on the callback host.
 *     tags: [OAuth providers]
 *     responses:
 *       200: { description: "{ url }" }
 *       401: { description: Not signed in }
 */
userRouter.post('/oauth/:provider/link', StartOAuthLink);

/**
 * @swagger
 * /api/v1/user/oauth/{provider}/link/start:
 *   get:
 *     summary: Browser hop that sets the link state cookie and redirects to the provider
 *     tags: [OAuth providers]
 *     parameters:
 *       - { in: query, name: ticket, required: true, schema: { type: string } }
 *     responses:
 *       302: { description: Redirect to the provider }
 */
userRouter.get('/oauth/:provider/link/start', OAuthLinkRedirect);

/**
 * @swagger
 * /api/v1/user/oauth/{provider}/refresh:
 *   post:
 *     summary: Exchange a refresh token for new tokens (internal, X-INTERNAL-TOKEN only)
 *     description: Not routed by the gateway. 400 refresh_rejected when the provider refuses the token, 503 when it cannot be reached.
 *     tags: [OAuth providers]
 *     responses:
 *       200: { description: New tokens }
 */
userRouter.post('/oauth/:provider/refresh', RefreshOAuthToken);
