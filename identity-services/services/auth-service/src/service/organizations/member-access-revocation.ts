import { Op, type Transaction } from 'sequelize';
import { InvitedUser, RefreshToken, User } from '@/db';
import { normalizeEmail } from '@/utils/account-id';
import { revokePendingInvitations } from './pending-invitation-revocation';

export const revokeRefreshTokens = async (
    accountId: string,
    transaction: Transaction,
): Promise<{ id: string; email: string }[]> => {
    const [users, invitedUsers] = await Promise.all([
        User.findAll({
            where: { account_id: accountId },
            attributes: ['id', 'email'],
            transaction,
        }),
        InvitedUser.findAll({
            where: { account_id: accountId },
            attributes: ['id', 'email'],
            transaction,
        }),
    ]);
    const credentials = [...users, ...invitedUsers];
    if (credentials.length === 0) return [];

    await RefreshToken.destroy({
        where: { user_id: { [Op.in]: credentials.map((c) => c.id) } },
        transaction,
    });
    return credentials;
};

export const revokeAccessForRemovedAccount = async (
    organizationId: string,
    accountId: string,
    actorAccountId: string | null,
    transaction: Transaction,
): Promise<void> => {
    const credentials = await revokeRefreshTokens(accountId, transaction);
    if (credentials.length === 0) return;

    await revokePendingInvitations(
        {
            organizationId,
            emails: credentials.map((c) => normalizeEmail(c.email)),
            actorAccountId,
        },
        transaction,
    );
};
