import type { Transaction } from 'sequelize';
import { InvitedUser, RefreshToken, UserOTP } from '@/db';
import { emailEquals } from '@/utils/invited-user-email';
import { SELF_SIGNUP_METHOD } from '@/types/self-signup';
import { logger } from '@/utils/logger';

export const retireUnverifiedSelfSignups = async (
    email: string,
    transaction: Transaction,
): Promise<number> => {
    const row = await InvitedUser.findOne({ where: emailEquals(email), transaction });
    if (!row || row.email_verified_at !== null || row.signup_method !== SELF_SIGNUP_METHOD) {
        return 0;
    }
    await UserOTP.destroy({ where: { invited_user_id: row.id }, transaction });
    await RefreshToken.destroy({ where: { user_id: row.id }, transaction });
    await row.destroy({ transaction });
    logger.warn(
        { retiredSelfSignupId: row.id },
        'Retired an unverified email sign-up: the address was proven by another provider',
    );
    return 1;
};
