import { BaseService } from '@/service/invited-users/invited-user.base.service';
import { InvitedUser, Membership, UserOTP, RefreshToken } from '@/db';
import { sequelize } from '@/db/sequalize';
import { randomBytes } from 'node:crypto';
import { comparePassword, hashPassword } from '@/utils/handle-password';
import { verifyRefreshToken } from '@/utils/handle-token';
import { personalOrgId } from '@/utils/org-id';
import { env } from '@/config/env';
import { MAX_OTP_ATTEMPTS, NIL_INVITED_USER_ID, otpAttempts } from '@/utils/otp-attempts';
import { Op, QueryTypes, type Transaction } from 'sequelize';
import { HttpError } from '@launchpad/common';
import { InvitedUserLoginInput, AuthenticateUserInput } from '@/types/auth.invited_user.types';
import { OTP_PURPOSE } from '@/types/otp-purpose';
import { linkAccountForVerifiedIdentity } from '@/service/account-link.service';
import { findCredentialRow } from '@/service/organizations/switch-org.service';

const INVALID_CREDENTIALS = 'Wrong email or password';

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

export class InvitedUserAuthService extends BaseService {
    public async login(input: Omit<InvitedUserLoginInput, 'infra_id'>) {
        const { email, password } = input;
        return sequelize.transaction(async (transaction) => {
            const user = await InvitedUser.findOne({ where: { email }, transaction });
            if (!user) {
                await comparePassword(password, await unknownUserHash());
                throw new HttpError(401, INVALID_CREDENTIALS);
            }

            if (user.password_reset_required_at) {
                throw new HttpError(
                    401,
                    'Password reset required - use "Forgot password" to set a new one',
                );
            }

            const isValid = await comparePassword(password, user.password_hash);
            if (!isValid) throw new HttpError(401, INVALID_CREDENTIALS);

            if (!user.email_verified_at) {
                throw new HttpError(
                    401,
                    'Account not verified — check your email for the verification code',
                );
            }

            const refreshToken = await this.createRefreshToken(user.id, transaction);
            return this.buildAuthResponse(user, refreshToken.token_id, undefined, {
                accountId: user.account_id,
                orgId: refreshToken.active_org_id,
            });
        });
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

        return sequelize.transaction(async (transaction) => {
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
            await otpAttempts.resetAttempts(claim.userId);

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
