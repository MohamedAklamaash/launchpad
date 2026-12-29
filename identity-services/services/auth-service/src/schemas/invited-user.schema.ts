import { sanitizeDisplayName, z } from '@launchpad/common';
import { USER_ROLE } from '@/types/auth.invited_user.types';

export const registerSchema = z.object({
    body: z.object({
        email: z.email(),
        password: z.string().min(10).max(72),
        user_name: z.string().max(200).transform(sanitizeDisplayName).pipe(z.string().min(3)),
        infra_id: z.uuid(),
        role: z.enum(USER_ROLE),
    }),
});

export const signupSchema = z.object({
    body: z.object({
        email: z.email(),
        user_name: z.string().max(200).transform(sanitizeDisplayName).pipe(z.string().min(2)),
    }),
});

export const loginSchema = z.object({
    body: z.object({
        email: z.email(),
        password: z.string().min(6),
    }),
});

export const otpSchema = z.object({
    query: z.object({
        email: z.email(),
        otp: z.string().length(6),
    }),
});

export const otpBodySchema = z.object({
    body: z.object({
        email: z.email(),
        otp: z.string().length(6),
        new_password: z.string().min(10).max(72).optional(),
    }),
});

export const forgotPasswordSchema = z.object({
    body: z.object({
        email: z.email(),
    }),
});

export const verifyResetSchema = z.object({
    body: z.object({
        email: z.email(),
        otp: z.string().length(6),
    }),
});

export const resetPasswordSchema = z.object({
    body: z.object({
        token: z.string(),
        newPassword: z.string().min(10).max(72),
    }),
});

export const updatePasswordSchema = z.object({
    body: z.object({
        oldPassword: z.string().min(6),
        newPassword: z.string().min(10).max(72),
    }),
});

export const refreshSchema = z.object({
    body: z.object({
        token: z.string(),
    }),
});

export const switchOrgSchema = z.object({
    body: z.object({
        organization_id: z.uuid(),
        refresh_token: z.string(),
    }),
});

export const revokeSchema = z.object({
    body: z.object({
        refreshToken: z.string().optional(),
    }),
});
