import { Transaction } from 'sequelize';
import crypto from 'crypto';
import { RefreshToken, UserOTP } from '@/db';
import { signAccessToken, signRefreshToken, AccessTokenPayload } from '@/utils/handle-token';
import { generateOTP } from '@/utils/generate-otp';
import { personalOrgId } from '@/utils/org-id';
import { env } from '@/config/env';
import { AuthResponse, USER_ROLE, UserData } from '@/types/auth.invited_user.types';
import { OtpPurpose } from '@/types/otp-purpose';

export interface AuthOrgContext {
    accountId?: string | null;
    orgId?: string | null;
}

export abstract class BaseService {
    protected async createRefreshToken(
        userId: string,
        transaction: Transaction,
        activeOrgId?: string,
    ) {
        const expiresAt = new Date();
        expiresAt.setDate(expiresAt.getDate() + 30);

        return RefreshToken.create(
            {
                user_id: userId,
                token_id: crypto.randomUUID(),
                expires_at: expiresAt,
                active_org_id: env.ORGS_ENABLED ? (activeOrgId ?? personalOrgId(userId)) : null,
            },
            { transaction },
        );
    }

    protected buildAuthResponse(
        user: {
            id: string;
            email: string;
            user_name: string;
            role: string | USER_ROLE;
            roles?: Record<string, string>;
            infra_id: string[];
            created_at?: Date;
            profile_url?: string;
            email_verified_at?: Date | null;
        },
        refreshTokenId: string,
        authTime?: number,
        orgContext?: AuthOrgContext,
    ): AuthResponse {
        const auth_time = authTime ?? Math.floor(Date.now() / 1000);
        const tokenClaims: AccessTokenPayload = {
            sub: user.id,
            email: user.email,
            user_name: user.user_name,
            role: user.role,
            roles: user.roles,
            auth_time,
        };
        const verified = user.email_verified_at !== null;
        if (env.ORGS_ENABLED && verified && orgContext?.orgId) {
            tokenClaims.org_id = orgContext.orgId;
            if (orgContext.accountId) {
                tokenClaims.account_id = orgContext.accountId;
            }
        }
        return {
            user: {
                id: user.id,
                email: user.email,
                user_name: user.user_name,
                role: user.role as USER_ROLE,
                roles: user.roles,
                infra_id: user.infra_id || [],
                createdAt: user.created_at
                    ? user.created_at.toISOString()
                    : new Date().toISOString(),
                profile_url: user.profile_url,
            } as UserData,
            accessToken: signAccessToken(tokenClaims),
            refreshToken: signRefreshToken({ sub: user.id, tokenId: refreshTokenId, auth_time }),
            access_token: signAccessToken(tokenClaims),
            refresh_token: signRefreshToken({ sub: user.id, tokenId: refreshTokenId, auth_time }),
        };
    }

    protected async createOTP(
        userId: string,
        infraId: string,
        purpose: OtpPurpose,
        transaction: Transaction,
    ) {
        await UserOTP.destroy({ where: { invited_user_id: userId, purpose }, transaction });

        const expiresAt = new Date();
        expiresAt.setMinutes(expiresAt.getMinutes() + 10);
        return UserOTP.create(
            {
                invited_user_id: userId,
                otp: generateOTP(),
                expires_at: expiresAt,
                infra_id: infraId,
                purpose,
            },
            { transaction },
        );
    }
}
