import { Request, Response } from 'express';
import { HttpError } from '@launchpad/common';
import { env } from '@/config/env';
import { EmailSignupService } from '@/service/invited-users/email-signup.service';
import { googleSignInConfigured } from '@/service/google/google-oidc.service';
import { enabledOAuthProviders, oauthLoginPath } from '@/service/oauth/registry';
import { logger } from '@/utils/logger';
import { rethrowAsHttpError } from './shared';

const emailSignupService = new EmailSignupService();

const clientIp = (req: Request): string => {
    const forwarded = req.headers['x-forwarded-for'];
    const first = (Array.isArray(forwarded) ? forwarded[0] : forwarded)?.split(',')[0]?.trim();
    return first || req.ip || 'unknown';
};

const oauthMethods = () => [
    { id: 'github', label: 'GitHub', login_path: '/api/user/login' },
    ...(googleSignInConfigured()
        ? [{ id: 'google', label: 'Google', login_path: '/api/user/google/login' }]
        : []),
    ...enabledOAuthProviders().map((p) => ({
        id: p.id,
        label: p.label,
        login_path: oauthLoginPath(p.id),
    })),
];

export const GetSignInMethods = (_req: Request, res: Response) =>
    res.status(200).json({
        github: true,
        google: googleSignInConfigured(),
        email_signup: env.EMAIL_SIGNUP_ENABLED && env.ORGS_ENABLED,
        methods: oauthMethods(),
    });

export const SignUpWithEmail = async (req: Request, res: Response) => {
    if (!env.EMAIL_SIGNUP_ENABLED || !env.ORGS_ENABLED) {
        return rethrowAsHttpError(new HttpError(404, 'Sign-up with email is not turned on'));
    }
    const { email, user_name } = req.body as { email: string; user_name: string };
    emailSignupService
        .requestSignup({ email, user_name, ip: clientIp(req) })
        .catch((error: unknown) => {
            logger.error({ error }, 'SignUpWithEmail background task failed');
        });
    return res.status(202).json({
        message: 'If this address can be used, a 6-digit code has been sent to it.',
    });
};
