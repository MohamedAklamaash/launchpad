import { BaseService } from '@/service/invited-users/invited-user.base.service';
import { emailEquals } from '@/utils/invited-user-email';
import { createHash } from 'node:crypto';
import { InvitedUser, User, UserOTP, PasswordSettings, RefreshToken } from '@/db';
import { sequelize } from '@/db/sequalize';
import { hashPassword, comparePassword } from '@/utils/handle-password';
import { assertPasswordAllowed } from '@/utils/password-policy';
import { signAccessToken, verifyAccessToken } from '@/utils/handle-token';
import {
    MAX_OTP_ATTEMPTS,
    NIL_INVITED_USER_ID,
    loginFailures,
    otpAttempts,
} from '@/utils/otp-attempts';
import { Op, type Transaction } from 'sequelize';
import { HttpError, FORGOT_PASSWORD_EVENT } from '@launchpad/common';
import {
    InvitedUserForgotPasswordInput,
    InvitedUserVerifyResetOtpInput,
    InvitedUserResetPasswordInput,
    InvitedUserUpdatePasswordInput,
} from '@/types/auth.invited_user.types';
import { userAuthenticationQueue } from '@/messaging/producer/user-created.message';
import { OTP_PURPOSE } from '@/types/otp-purpose';
import { NO_INFRA_ID, SELF_SIGNUP_METHOD } from '@/types/self-signup';
import { AuthIdentity } from '@/db';

const passwordFingerprint = (passwordHash: string): string =>
    createHash('sha256').update(passwordHash).digest('hex').slice(0, 32);

export class PasswordService extends BaseService {
    public async requestPasswordReset(input: InvitedUserForgotPasswordInput): Promise<void> {
        const { email, infra_id } = input;

        try {
            if (await otpAttempts.shouldThrottleForgotPassword(email)) return;
        } catch (error) {
            console.error('shouldThrottleForgotPassword check failed, proceeding', error);
        }

        await sequelize.transaction(async (transaction) => {
            const user = await InvitedUser.findOne({ where: emailEquals(email), transaction });
            if (!user) {
                await this.noticeGithubOnlyAccount(email, transaction);
                return;
            }

            if (user.signup_method === SELF_SIGNUP_METHOD && !user.email_verified_at) return;

            const selfSignup = user.signup_method === SELF_SIGNUP_METHOD;
            const targetInfraId = infra_id || user.infra_id[0] || (selfSignup ? NO_INFRA_ID : null);
            if (!targetInfraId) return;

            const otp = await this.createOTP(
                user.id,
                targetInfraId,
                OTP_PURPOSE.PASSWORD_RESET,
                transaction,
            );

            await userAuthenticationQueue.add(
                FORGOT_PASSWORD_EVENT,
                {
                    user_id: user.id,
                    email,
                    otp: otp.otp,
                    infra_id: targetInfraId,
                    source: 'forgot-password',
                    user_name: user.user_name,
                },
                { removeOnComplete: true, removeOnFail: { age: 3600 } },
            );
        });
    }

    private async noticeGithubOnlyAccount(email: string, transaction: Transaction): Promise<void> {
        const providerUser = await User.findOne({ where: emailEquals(email), transaction });
        if (!providerUser) return;
        await userAuthenticationQueue.add(
            FORGOT_PASSWORD_EVENT,
            {
                email: providerUser.email,
                user_name: providerUser.user_name,
                source: 'forgot-password-github',
                github_only: true,
                providers: await this.providersOf(providerUser, transaction),
            },
            { removeOnComplete: true, removeOnFail: { age: 3600 } },
        );
    }

    private async providersOf(user: User, transaction: Transaction): Promise<string[]> {
        const providers: string[] = [];
        if ((user.metadata as { github?: unknown } | null)?.github) providers.push('GitHub');
        const google = await AuthIdentity.findOne({
            where: { provider: 'google', credential_id: user.id },
            transaction,
        });
        if (google) providers.push('Google');
        return providers.length > 0 ? providers : ['GitHub'];
    }

    public async verifyResetOTP(input: InvitedUserVerifyResetOtpInput) {
        const { email, otp } = input;
        const purpose = OTP_PURPOSE.PASSWORD_RESET;

        const claim = await otpAttempts.claimAttempt(email);

        if (claim && claim.attempts > MAX_OTP_ATTEMPTS) {
            await UserOTP.destroy({ where: { invited_user_id: claim.userId, purpose } });
            throw new HttpError(429, 'Too many attempts — request a new code');
        }

        const lookupUserId = claim?.userId ?? NIL_INVITED_USER_ID;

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

            const credential = await InvitedUser.findByPk(claim.userId, { transaction });
            if (!credential) throw new HttpError(400, 'Invalid or expired OTP');

            await otpRecord.destroy({ transaction });
            await otpAttempts.resetAttempts(claim.userId, transaction);

            return signAccessToken(
                {
                    sub: claim.userId,
                    email: claim.email,
                    scope: 'password_reset',
                    user_name: claim.user_name,
                    role: claim.role,
                    pwf: passwordFingerprint(credential.password_hash),
                },
                '5m',
            );
        });
    }

    public async resetPassword(input: InvitedUserResetPasswordInput) {
        const { reset_token: resetToken, new_password: newPassword } = input;

        const payload = verifyAccessToken(resetToken);
        if (!payload || payload.scope !== 'password_reset')
            throw new HttpError(401, 'Invalid reset token');

        return sequelize.transaction(async (transaction) => {
            const user = await InvitedUser.findByPk(payload.sub, { transaction });
            if (!user) throw new HttpError(404, 'User not found');
            if (payload.pwf !== passwordFingerprint(user.password_hash)) {
                throw new HttpError(401, 'This reset link was already used. Request a new code.');
            }

            assertPasswordAllowed(newPassword, { email: user.email, name: user.user_name });
            user.password_hash = await hashPassword(newPassword);
            user.forgot_password = false;
            user.password_reset_required_at = null;
            await user.save({ transaction });

            const expiresAt = new Date();
            expiresAt.setDate(expiresAt.getDate() + 30);
            await PasswordSettings.upsert(
                { invited_user_id: user.id, expires_at: expiresAt },
                { transaction },
            );
            await RefreshToken.destroy({ where: { user_id: user.id }, transaction });
            await this.clearLoginFailures(user.email);

            return true;
        });
    }

    private async clearLoginFailures(email: string) {
        try {
            await loginFailures.clear(email);
        } catch (error) {
            console.error('loginFailures.clear failed after password change', error);
        }
    }

    public async updatePassword(input: InvitedUserUpdatePasswordInput) {
        const {
            user_id: userId,
            old_password: oldPassword,
            new_password: newPassword,
            org_id: session_org_id,
            account_id,
            auth_time,
        } = input;
        return sequelize.transaction(async (transaction) => {
            const user = await InvitedUser.findByPk(userId, { transaction });
            if (!user) throw new HttpError(404, 'User not found');

            const valid = await comparePassword(oldPassword, user.password_hash);
            if (!valid) throw new HttpError(401, 'Invalid current password');
            assertPasswordAllowed(newPassword, { email: user.email, name: user.user_name });
            if (await comparePassword(newPassword, user.password_hash)) {
                throw new HttpError(
                    400,
                    'The new password must be different from the current one.',
                );
            }

            user.password_hash = await hashPassword(newPassword);
            await user.save({ transaction });

            const expiresAt = new Date();
            expiresAt.setDate(expiresAt.getDate() + 30);
            await PasswordSettings.upsert(
                { invited_user_id: user.id, expires_at: expiresAt },
                { transaction },
            );
            await RefreshToken.destroy({ where: { user_id: user.id }, transaction });
            const session = await this.createRefreshToken(user.id, transaction, session_org_id);

            return this.buildAuthResponse(user, session.token_id, auth_time, {
                accountId: account_id,
                orgId: session_org_id,
            });
        });
    }

    public async isPasswordExpired(userId: string) {
        const settings = await PasswordSettings.findOne({ where: { invited_user_id: userId } });
        if (!settings) return false;
        return settings.expires_at.getTime() < Date.now();
    }
}
