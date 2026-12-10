import { sanitizeDisplayName } from '@launchpad/common';
import { Transaction } from 'sequelize';
import { Account, InvitedUser, User } from '@/db';
import { sequelize } from '@/db/sequalize';
import { accountIdForEmail, normalizeEmail } from '@/utils/account-id';
import { logger } from '@/utils/logger';

export type CredentialTable = 'users' | 'invited_users';

export interface LinkAccountInput {
    email: string;
    displayName: string;
    table: CredentialTable;
    rowId: string;
    transaction: Transaction;
}

export const linkAccountForVerifiedIdentity = async (
    input: LinkAccountInput,
): Promise<string | null> => {
    const accountId = accountIdForEmail(input.email);

    await sequelize.query('SELECT pg_advisory_xact_lock(hashtext(:key))', {
        replacements: { key: `account-link:${accountId}` },
        transaction: input.transaction,
    });

    const [existingUser, existingInvitedUser] = await Promise.all([
        User.findOne({ where: { account_id: accountId }, transaction: input.transaction }),
        InvitedUser.findOne({ where: { account_id: accountId }, transaction: input.transaction }),
    ]);

    const isThisRow = (table: CredentialTable, rowId: string) =>
        table === input.table && rowId === input.rowId;

    const conflictsWithAnotherRow =
        (existingUser && !isThisRow('users', existingUser.id)) ||
        (existingInvitedUser && !isThisRow('invited_users', existingInvitedUser.id));

    if (conflictsWithAnotherRow) {
        logger.warn(
            {
                accountBackfillCollision: {
                    email: normalizeEmail(input.email),
                    accountId,
                    blockedTable: input.table,
                    blockedRowId: input.rowId,
                },
            },
            'Declined to auto-link a credential row to an Account already linked to a different row at verify time — needs manual review',
        );
        return null;
    }

    await Account.findOrCreate({
        where: { id: accountId },
        defaults: {
            id: accountId,
            email: normalizeEmail(input.email),
            display_name: sanitizeDisplayName(input.displayName) || null,
        },
        transaction: input.transaction,
    });

    if (input.table === 'users') {
        await User.update(
            { account_id: accountId },
            { where: { id: input.rowId, account_id: null }, transaction: input.transaction },
        );
    } else {
        await InvitedUser.update(
            { account_id: accountId },
            { where: { id: input.rowId, account_id: null }, transaction: input.transaction },
        );
    }

    return accountId;
};
