import { BaseService } from '@/service/invited-users/invited-user.base.service';
import { emailEquals } from '@/utils/invited-user-email';
import { InvitedUser, Membership, UserOTP, RefreshToken } from '@/db';
import { sequelize } from '@/db/sequalize';
import { randomBytes } from 'node:crypto';
import { comparePassword, hashPassword } from '@/utils/handle-password';
import { assertPasswordAllowed } from '@/utils/password-policy';
import { verifyRefreshToken } from '@/utils/handle-token';
import { personalOrgId } from '@/utils/org-id';
import { env } from '@/config/env';
import {
    loginFailures,
    MAX_OTP_ATTEMPTS,
    NIL_INVITED_USER_ID,
    otpAttempts,
    type OTPAttemptClaim,
} from '@/utils/otp-attempts';
import { Op, QueryTypes, type Transaction } from 'sequelize';
import { HttpError } from '@launchpad/common';
import { InvitedUserLoginInput, AuthenticateUserInput } from '@/types/auth.invited_user.types';
import { OTP_PURPOSE } from '@/types/otp-purpose';
import { linkAccountForVerifiedIdentity } from '@/service/account-link.service';
import { findCredentialRow } from '@/service/organizations/switch-org.service';
import { ensurePersonalOrganization } from '@/service/organizations/personal-org.service';
import { PublishUserRegistered } from '@/messaging/producer/user-created.message';
import { SELF_SIGNUP_METHOD } from '@/types/self-signup';
import { logger } from '@/utils/logger';

const INVALID_CREDENTIALS = 'Wrong email or password';

const tooManyLoginFailures = (seconds: number) => {
    const minutes = Math.max(1, Math.ceil(seconds / 60));
    return `Too many failed sign-ins for this email. Try again in ${minutes} minute${minutes === 1 ? '' : 's'}.`;
};

const loginBlockedForSeconds = async (email: string): Promise<number> => {
    try {
        return await loginFailures.blockedForSeconds(email);
    } catch (error) {
        console.error('login failure limiter unavailable, allowing the attempt', error);
        return 0;
    }
};

const recordLoginFailure = async (email: string): Promise<void> => {
    try {
        await loginFailures.record(email);
    } catch (error) {
        console.error('could not record a failed login', error);
    }
};

const clearLoginFailures = async (email: string): Promise<void> => {
    try {
        await loginFailures.clear(email);
    } catch (error) {
        console.error('could not clear failed logins', error);
    }
};

let unknownUserHashPromise: Promise<string> | undefined;
const unknownUserHash = (): Promise<string> =>
    (unknownUserHashPromise ??= hashPassword(randomBytes(32).toString('hex')));

const passwordHashForFirstVerification = (newPassword?: string): Promise<string> =>
    hashPassword(newPassword ?? randomBytes(32).toString('hex'));

const credentialForRefresh = async (userId: string, transaction: Transaction) => {
    const invited = await InvitedUser.findByPk(userId, { transaction });
    if (invited) return invited;
    return findCredentialRow(userId, transaction);
};

const ensureSelfSignupOrg = async (user: {
    id: string;
    user_name: string;
    account_id: string | null;
}): Promise<void> => {
    if (!env.ORGS_ENABLED) return;
    try {
        await ensurePersonalOrganization({
            id: user.id,
            account_id: user.account_id,
            user_name: user.user_name,
        });
    } catch (error) {
        logger.error({ error, userId: user.id }, 'Failed to ensure personal org at sign-in');
    }
};

export class InvitedUserAuthService extends BaseService {
    public async login(input: Omit<InvitedUserLoginInput, 'infra_id'>) {
        const { email, password } = input;
        const blockedFor = await loginBlockedForSeconds(email);
        if (blockedFor > 0) {
            throw new HttpError(429, tooManyLoginFailures(blockedFor), {
                retry_after_seconds: blockedFor,
            });
        }
        let selfSignup: InvitedUser | null = null;
        const session = await sequelize.transaction(async (transaction) => {
            const user = await InvitedUser.findOne({ where: emailEquals(email), transaction });
            if (!user) {
                await comparePassword(password, await unknownUserHash());
                await recordLoginFailure(email);
                throw new HttpError(401, INVALID_CREDENTIALS);
            }

            if (user.password_reset_required_at) {
                throw new HttpError(
                    401,
                    'Password reset required - use "Forgot password" to set a new one',
                );
            }

            const isValid = await comparePassword(password, user.password_hash);
            if (!isValid) {
                await recordLoginFailure(email);
                throw new HttpError(401, INVALID_CREDENTIALS);
            }
            await clearLoginFailures(email);

            if (!user.email_verified_at) {
                throw new HttpError(
                    401,
                    'Account not verified — check your email for the verification code',
                );
            }

            const refreshToken = await this.createRefreshToken(user.id, transaction);
            if (user.signup_method === SELF_SIGNUP_METHOD) selfSignup = user;
            return this.buildAuthResponse(user, refreshToken.token_id, undefined, {
                accountId: user.account_id,
                orgId: refreshToken.active_org_id,
            });
        });
        if (selfSignup) await ensureSelfSignupOrg(selfSignup);
        return session;
    }

    public async authenticateWithOTP(input: AuthenticateUserInput) {
        const { email, otp, newPassword } = input;
        const purpose = OTP_PURPOSE.REGISTER;

        const claim = await otpAttempts.claimAttempt(email);

        if (claim && claim.attempts > MAX_OTP_ATTEMPTS) {
            await UserOTP.destroy({ where: { invited_user_id: claim.userId, purpose } });
            throw new HttpError(429, 'Too many attempts — request a new code');
        }

        const lookupUserId = claim?.userId ?? NIL_INVITED_USER_ID;
        const passwordHash = await passwordHashForFirstVerification(newPassword);

        const session = await sequelize.transaction(async (transaction) => {
            const otpRecord = await UserOTP.findOne({
                where: {
                    invited_user_id: lookupUserId,
                    otp,
                    purpose,
                    expires_at: { [Op.gt]: new Date() },
                },
                transaction,
            });
            if (!claim || !otpRecord) {
                throw new HttpError(400, 'Invalid or expired OTP');
            }
            const selfSignup = claim.signupMethod === SELF_SIGNUP_METHOD;
            if (selfSignup && newPassword === undefined) {
                throw new HttpError(400, 'Choose a password to finish creating your account');
            }
            if (newPassword !== undefined) {
                assertPasswordAllowed(newPassword, { email: claim.email, name: claim.user_name });
            }

            const [{ email_verified_at: emailVerifiedAt }] = await sequelize.query<{
                email_verified_at: Date;
            }>(
                `UPDATE invited_users
                    SET is_authenticated = true,
                        email_verified_at = COALESCE(email_verified_at, NOW()),
                        password_hash = CASE
                            WHEN email_verified_at IS NULL THEN :passwordHash
                            ELSE password_hash
                        END,
                        password_reset_required_at = CASE
                            WHEN email_verified_at IS NULL AND :markResetRequired THEN NOW()
                            ELSE password_reset_required_at
                        END
                  WHERE id = :userId
              RETURNING email_verified_at`,
                {
                    replacements: {
                        userId: claim.userId,
                        passwordHash,
                        markResetRequired: newPassword === undefined,
                    },
                    type: QueryTypes.SELECT,
                    transaction,
                },
            );
            await otpRecord.destroy({ transaction });
            await otpAttempts.resetAttempts(claim.userId, transaction);

            const accountId =
                claim.accountId ??
                (await linkAccountForVerifiedIdentity({
                    email: claim.email,
                    displayName: claim.user_name,
                    table: 'invited_users',
                    rowId: claim.userId,
                    transaction,
                }));

            const refreshToken = await this.createRefreshToken(claim.userId, transaction);
            return this.buildAuthResponse(
                {
                    id: claim.userId,
                    email: claim.email,
                    user_name: claim.user_name,
                    role: claim.role,
                    roles: claim.roles,
                    infra_id: claim.infra_id,
                    created_at: claim.created_at,
                    email_verified_at: emailVerifiedAt,
                },
                refreshToken.token_id,
                undefined,
                { accountId, orgId: refreshToken.active_org_id },
            );
        });
        if (claim?.signupMethod === SELF_SIGNUP_METHOD) await this.finishSelfSignup(claim);
        return session;
    }

    private async finishSelfSignup(claim: OTPAttemptClaim): Promise<void> {
        const row = await InvitedUser.findByPk(claim.userId);
        if (!row) return;
        try {
            PublishUserRegistered({
                id: row.id,
                email: row.email,
                user_name: row.user_name,
                created_at: row.created_at,
                infra_id: [],
                role: row.role,
                roles: {},
                updated_at: row.updated_at,
                metadata: row.metadata ?? {},
                invited_by: row.id,
            });
        } catch (error) {
            logger.error({ error, userId: row.id }, 'Failed to publish user registered event');
        }
        await ensureSelfSignupOrg(row);
    }

    public async refresh(token: string) {
        const payload = verifyRefreshToken(token);
        return sequelize.transaction(async (transaction) => {
            const tokenRecord = await RefreshToken.findOne({
                where: { token_id: payload.tokenId, user_id: payload.sub },
                transaction,
                lock: transaction.LOCK.UPDATE,
            });
            if (!tokenRecord) throw new HttpError(401, 'Invalid token');

            const user = await credentialForRefresh(payload.sub, transaction);
            if (!user) throw new HttpError(401, 'Invalid token');

            let activeOrgId = env.ORGS_ENABLED
                ? (tokenRecord.active_org_id ?? personalOrgId(user.id))
                : undefined;

            if (env.ORGS_ENABLED && activeOrgId) {
                const personalOrg = personalOrgId(user.id);
                if (activeOrgId !== personalOrg) {
                    const membership = user.account_id
                        ? await Membership.findOne({
                              where: {
                                  organization_id: activeOrgId,
                                  account_id: user.account_id,
                                  removed_at: null,
                              },
                              transaction,
                          })
                        : null;
                    if (!membership) activeOrgId = personalOrg;
                }
            }

            await tokenRecord.destroy({ transaction });
            const newTokenRecord = await this.createRefreshToken(user.id, transaction, activeOrgId);

            return this.buildAuthResponse(user, newTokenRecord.token_id, payload.auth_time, {
                accountId: user.account_id,
                orgId: activeOrgId,
            });
        });
    }

    public async revokeRefreshTokensForUser(userId: string) {
        return sequelize.transaction(async (transaction) => {
            await RefreshToken.destroy({ where: { user_id: userId }, transaction });
            return true;
        });
    }
}
