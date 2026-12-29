import { Op, type Transaction } from 'sequelize';
import { InvitedUser, User } from '@/db';
import { personalOrgId } from '@/utils/org-id';

export const hasVerifiedCredential = async (
    accountId: string,
    transaction?: Transaction,
): Promise<boolean> => {
    const [users, invitedUsers] = await Promise.all([
        User.findAll({ where: { account_id: accountId }, attributes: ['id'], transaction }),
        InvitedUser.findAll({
            where: { account_id: accountId },
            attributes: ['id', 'email_verified_at'],
            transaction,
        }),
    ]);
    const holders = [...users, ...invitedUsers];
    if (holders.length !== 1) return false;
    return users.length === 1 || invitedUsers[0]!.email_verified_at != null;
};

export interface OrgOwnerRef {
    id: string;
    owner_account_id: string;
}

export const personalOrgIdsAmong = async (
    orgs: OrgOwnerRef[],
    transaction?: Transaction,
): Promise<Set<string>> => {
    if (orgs.length === 0) return new Set();
    const query = {
        where: { account_id: { [Op.in]: [...new Set(orgs.map((org) => org.owner_account_id))] } },
        attributes: ['id', 'account_id'],
        transaction,
    };
    const [users, invitedUsers] = await Promise.all([
        User.findAll(query),
        InvitedUser.findAll(query),
    ]);
    const derived = new Set(
        [...users, ...invitedUsers].map((user) => `${user.account_id}:${personalOrgId(user.id)}`),
    );
    return new Set(
        orgs.filter((org) => derived.has(`${org.owner_account_id}:${org.id}`)).map((org) => org.id),
    );
};

export const isPersonalOrganization = async (
    organizationId: string,
    ownerAccountId: string,
    transaction?: Transaction,
): Promise<boolean> =>
    (
        await personalOrgIdsAmong(
            [{ id: organizationId, owner_account_id: ownerAccountId }],
            transaction,
        )
    ).has(organizationId);
