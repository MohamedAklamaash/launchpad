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

userRouter.get('/login', LoginWithGitHub);

userRouter.get('/callback', GitHubCallback);

userRouter.get('/me', GetCurrentUser);

userRouter.get('/google/login', LoginWithGoogle);

userRouter.get('/google/callback', GoogleCallback);

userRouter.post('/github/link', StartGitHubLink);
userRouter.delete('/github/link', DisconnectGitHub);

userRouter.get('/github/link/start', GitHubLinkRedirect);

userRouter.get('/callback/link', GitHubLinkCallback);

userRouter.get('/oauth/:provider/login', OAuthLogin);

userRouter.get('/oauth/:provider/callback', OAuthCallback);

userRouter.post('/oauth/:provider/link', StartOAuthLink);

userRouter.get('/oauth/:provider/link/start', OAuthLinkRedirect);

userRouter.post('/oauth/:provider/refresh', RefreshOAuthToken);
