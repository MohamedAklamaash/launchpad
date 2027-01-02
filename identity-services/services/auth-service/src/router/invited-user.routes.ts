import { Router } from 'express';
import { validateRequest } from '@launchpad/common';
import {
    RegisterInvitedUser,
    ListInvitedUsers,
    RemoveMemberFromOrg,
    LoginUser,
    AuthenticateOTP,
    AuthenticateOTPWithBody,
    ForgotPassword,
    VerifyResetOTP,
    ResetPassword,
    UpdatePassword,
    RefreshTokenForUser,
    RevokeRefreshToken,
    SwitchOrg,
    SignUpWithEmail,
    GetSignInMethods,
} from '@/controllers/invited-user.controller';
import {
    registerSchema,
    loginSchema,
    otpSchema,
    otpBodySchema,
    forgotPasswordSchema,
    verifyResetSchema,
    resetPasswordSchema,
    updatePasswordSchema,
    refreshSchema,
    revokeSchema,
    switchOrgSchema,
    signupSchema,
} from '@/schemas/invited-user.schema';
import { requireOrgsDisabled } from '@/middleware/orgs-enabled.middleware';

export const authRouter: Router = Router();

authRouter.post(
    '/register',
    validateRequest({ body: registerSchema.shape.body }),
    RegisterInvitedUser,
);

authRouter.get('/invited-users', requireOrgsDisabled, ListInvitedUsers);

authRouter.delete('/invited-users/:userId', requireOrgsDisabled, RemoveMemberFromOrg);

authRouter.post('/login', validateRequest({ body: loginSchema.shape.body }), LoginUser);

authRouter.get(
    '/authenticate-with-otp',
    validateRequest({ query: otpSchema.shape.query }),
    AuthenticateOTP,
);

authRouter.post(
    '/authenticate-with-otp',
    validateRequest({ body: otpBodySchema.shape.body }),
    AuthenticateOTPWithBody,
);

authRouter.post(
    '/forgot-password',
    validateRequest({ body: forgotPasswordSchema.shape.body }),
    ForgotPassword,
);

authRouter.post(
    '/verify-reset-otp',
    validateRequest({ body: verifyResetSchema.shape.body }),
    VerifyResetOTP,
);

authRouter.post(
    '/reset-password',
    validateRequest({ body: resetPasswordSchema.shape.body }),
    ResetPassword,
);

authRouter.post(
    '/update-password',
    validateRequest({ body: updatePasswordSchema.shape.body }),
    UpdatePassword,
);

authRouter.post(
    '/refresh',
    validateRequest({ body: refreshSchema.shape.body }),
    RefreshTokenForUser,
);

authRouter.post('/revoke', validateRequest({ body: revokeSchema.shape.body }), RevokeRefreshToken);

authRouter.post('/switch-org', validateRequest({ body: switchOrgSchema.shape.body }), SwitchOrg);

authRouter.get('/methods', GetSignInMethods);

authRouter.post('/signup', validateRequest({ body: signupSchema.shape.body }), SignUpWithEmail);
