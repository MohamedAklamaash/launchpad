import { sanitizeDisplayName } from '@launchpad/common';
import { Op, type Transaction } from 'sequelize';
import { Account, InvitedUser, User } from '@/db';
import { sequelize } from '@/db/sequalize';
import { accountIdForEmail, normalizeEmail } from '@/utils/account-id';
import { logger } from '@/utils/logger';

export interface AccountBackfillResult {
    accountsCreated: number;
    usersLinked: number;
    invitedUsersLinked: number;
    collisionGroups: number;
    unverifiedRowsSkipped: number;
    staleLinksUnlinked: number;
    sharedAccountRowsSkipped: number;
}

interface CredentialRow {
    id: string;
    email: string;
    user_name: string;
    email_verified_at?: Date | null;
    account_id?: string | null;
}

interface EmailGroup {
    accountId: string;
    displayName: string;
    userIds: string[];
    invitedUserIds: string[];
    holderCount: number;
}

const isLinkable = (row: CredentialRow): boolean => row.email_verified_at !== null;

const groupByNormalizedEmail = (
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

const planLinks = (groups: Map<string, EmailGroup>) => {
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

interface GroupLinkOutcome {
    usersLinked: number;
    invitedUsersLinked: number;
    skipped: number;
}

const holdsAccount = async (accountId: string, transaction: Transaction): Promise<boolean> => {
    const [user, invitedUser] = await Promise.all([
        User.findOne({ where: { account_id: accountId }, transaction }),
        InvitedUser.findOne({ where: { account_id: accountId }, transaction }),
    ]);
    return user !== null || invitedUser !== null;
};

const linkGroupUnderLock = (group: EmailGroup): Promise<GroupLinkOutcome> =>
    sequelize.transaction(async (transaction) => {
        await sequelize.query('SELECT pg_advisory_xact_lock(hashtext(:key))', {
            replacements: { key: `account-link:${group.accountId}` },
            transaction,
        });

        const rowCount = group.userIds.length + group.invitedUserIds.length;
        if (await holdsAccount(group.accountId, transaction)) {
            logger.warn(
                { accountBackfillSharedAccount: { accountId: group.accountId, raced: true } },
                'Account backfill: Account was claimed by another row before the link - skipped',
            );
            return { usersLinked: 0, invitedUsersLinked: 0, skipped: rowCount };
        }

        let usersLinked = 0;
        let invitedUsersLinked = 0;
        if (group.userIds.length > 0) {
            [usersLinked] = await User.update(
                { account_id: group.accountId },
                { where: { id: { [Op.in]: group.userIds }, account_id: null }, transaction },
            );
        }
        if (group.invitedUserIds.length > 0) {
            [invitedUsersLinked] = await InvitedUser.update(
                { account_id: group.accountId },
                { where: { id: { [Op.in]: group.invitedUserIds }, account_id: null }, transaction },
            );
        }
        return { usersLinked, invitedUsersLinked, skipped: 0 };
    });

const logCollisionsForReview = (
    allRows: (CredentialRow & { table: 'users' | 'invited_users' })[],
) => {
    const byEmail = new Map<string, (CredentialRow & { table: 'users' | 'invited_users' })[]>();
    for (const row of allRows) {
        const normalized = normalizeEmail(row.email);
        const existing = byEmail.get(normalized);
        if (existing) existing.push(row);
        else byEmail.set(normalized, [row]);
    }

    let collisionGroups = 0;
    for (const [email, rows] of byEmail) {
        if (rows.length < 2) continue;
        collisionGroups += 1;
        logger.warn(
            {
                accountBackfillCollision: {
                    email,
                    rows: rows.map((r) => ({
                        id: r.id,
                        table: r.table,
                        verified: r.email_verified_at !== null,
                    })),
                },
            },
            "Account backfill: multiple credential rows share a normalized email — review for an unverified row riding a verified identity's email before trusting any merge",
        );
    }
    return collisionGroups;
};

export const backfillAccounts = async (): Promise<AccountBackfillResult> => {
    const [staleLinksUnlinked] = await InvitedUser.update(
        { account_id: null },
        { where: { email_verified_at: null, account_id: { [Op.ne]: null } } },
    );

    const [users, invitedUsers] = await Promise.all([
        User.findAll({ attributes: ['id', 'email', 'user_name', 'account_id'] }),
        InvitedUser.findAll({
            attributes: ['id', 'email', 'user_name', 'email_verified_at', 'account_id'],
        }),
    ]);

    const userRows = users.map((u) => u.get({ plain: true }) as CredentialRow);
    const invitedUserRows = invitedUsers.map((u) => u.get({ plain: true }) as CredentialRow);

    const collisionGroups = logCollisionsForReview([
        ...userRows.map((r) => ({ ...r, table: 'users' as const })),
        ...invitedUserRows.map((r) => ({ ...r, table: 'invited_users' as const })),
    ]);
    const unverifiedRowsSkipped = invitedUserRows.filter((r) => !isLinkable(r)).length;

    const { linkable: groups, sharedAccountRowsSkipped } = planLinks(
        groupByNormalizedEmail(userRows, invitedUserRows),
    );

    if (groups.size === 0) {
        return {
            accountsCreated: 0,
            usersLinked: 0,
            invitedUsersLinked: 0,
            collisionGroups,
            unverifiedRowsSkipped,
            staleLinksUnlinked,
            sharedAccountRowsSkipped,
        };
    }

    const accountRecords = Array.from(groups.entries()).map(([email, group]) => ({
        id: group.accountId,
        email,
        display_name: sanitizeDisplayName(group.displayName) || null,
    }));

    const candidateIds = accountRecords.map((record) => record.id);
    const existingAccounts = await Account.findAll({
        where: { id: { [Op.in]: candidateIds } },
        attributes: ['id'],
    });
    const existingIds = new Set(existingAccounts.map((account) => account.id));
    const newAccountRecords = accountRecords.filter((record) => !existingIds.has(record.id));

    if (newAccountRecords.length > 0) {
        await Account.bulkCreate(newAccountRecords, { ignoreDuplicates: true });
    }

    let usersLinked = 0;
    let invitedUsersLinked = 0;
    let racedSkipped = 0;

    for (const group of groups.values()) {
        const outcome = await linkGroupUnderLock(group);
        usersLinked += outcome.usersLinked;
        invitedUsersLinked += outcome.invitedUsersLinked;
        racedSkipped += outcome.skipped;
    }

    const result: AccountBackfillResult = {
        accountsCreated: newAccountRecords.length,
        usersLinked,
        invitedUsersLinked,
        collisionGroups,
        unverifiedRowsSkipped,
        staleLinksUnlinked,
        sharedAccountRowsSkipped: sharedAccountRowsSkipped + racedSkipped,
    };

    logger.info({ accountBackfill: result }, 'Account backfill pass complete');

    return result;
};
