import { accountIdForEmail, normalizeEmail } from '@/utils/account-id';
import { logger } from '@/utils/logger';

export interface CredentialRow {
    id: string;
    email: string;
    user_name: string;
    email_verified_at?: Date | null;
    account_id?: string | null;
}

export interface EmailGroup {
    accountId: string;
    displayName: string;
    userIds: string[];
    invitedUserIds: string[];
    holderCount: number;
}

export const isLinkable = (row: CredentialRow): boolean => row.email_verified_at !== null;

export const groupByNormalizedEmail = (
    users: CredentialRow[],
    invitedUsers: CredentialRow[],
): Map<string, EmailGroup> => {
    const groups = new Map<string, EmailGroup>();

    const groupFor = (row: CredentialRow): EmailGroup => {
        const normalized = normalizeEmail(row.email);
        let group = groups.get(normalized);
        if (!group) {
            group = {
                accountId: accountIdForEmail(row.email),
                displayName: row.user_name,
                userIds: [],
                invitedUserIds: [],
                holderCount: 0,
            };
            groups.set(normalized, group);
        }
        return group;
    };

    const addRow = (row: CredentialRow, target: 'userIds' | 'invitedUserIds') => {
        const group = groupFor(row);
        if (row.account_id === group.accountId) group.holderCount += 1;
        else if (!row.account_id) group[target].push(row.id);
    };

    for (const user of users.filter(isLinkable)) addRow(user, 'userIds');
    for (const invitedUser of invitedUsers.filter(isLinkable))
        addRow(invitedUser, 'invitedUserIds');

    return groups;
};

export const planLinks = (groups: Map<string, EmailGroup>) => {
    const linkable = new Map<string, EmailGroup>();
    let sharedAccountRowsSkipped = 0;

    for (const [email, group] of groups) {
        const unlinkedCount = group.userIds.length + group.invitedUserIds.length;
        if (unlinkedCount === 0) continue;
        if (group.holderCount > 0 || unlinkedCount > 1) {
            sharedAccountRowsSkipped += unlinkedCount;
            logger.warn(
                {
                    accountBackfillSharedAccount: {
                        email,
                        accountId: group.accountId,
                        existingHolders: group.holderCount,
                        skippedUsers: group.userIds,
                        skippedInvitedUsers: group.invitedUserIds,
                    },
                },
                'Account backfill: refusing to link a credential row into an Account another row holds or contests - confirm one person controls both before linking by hand',
            );
            continue;
        }
        linkable.set(email, group);
    }
    return { linkable, sharedAccountRowsSkipped };
};
