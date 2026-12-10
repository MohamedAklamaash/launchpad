import { QueryTypes, type Transaction } from 'sequelize';
import { sequelize } from '@/db/sequalize';
import type { OrgRole } from '@/types/org-role';

interface MembershipVersionRow {
    version: number;
}

export const bumpMembershipVersion = async (
    membershipId: string,
    newRole: OrgRole,
    transaction: Transaction,
): Promise<number> => {
    const rows = await sequelize.query<MembershipVersionRow>(
        `UPDATE memberships
            SET role = :role, version = version + 1, updated_at = NOW()
          WHERE id = :membershipId
          RETURNING version`,
        {
            replacements: { membershipId, role: newRole },
            type: QueryTypes.SELECT,
            transaction,
        },
    );
    const row = rows[0];
    if (!row) {
        throw new Error(`Membership ${membershipId} not found`);
    }
    return row.version;
};

export const bumpMembershipVersionForRemoval = async (
    membershipId: string,
    transaction: Transaction,
): Promise<number> => {
    const rows = await sequelize.query<MembershipVersionRow>(
        `UPDATE memberships
            SET removed_at = NOW(), version = version + 1, updated_at = NOW()
          WHERE id = :membershipId
          RETURNING version`,
        {
            replacements: { membershipId },
            type: QueryTypes.SELECT,
            transaction,
        },
    );
    const row = rows[0];
    if (!row) {
        throw new Error(`Membership ${membershipId} not found`);
    }
    return row.version;
};

export const reviveMembershipVersion = async (
    membershipId: string,
    newRole: OrgRole,
    transaction: Transaction,
): Promise<number> => {
    const rows = await sequelize.query<MembershipVersionRow>(
        `UPDATE memberships
            SET role = :role, removed_at = NULL, version = version + 1, updated_at = NOW()
          WHERE id = :membershipId
          RETURNING version`,
        {
            replacements: { membershipId, role: newRole },
            type: QueryTypes.SELECT,
            transaction,
        },
    );
    const row = rows[0];
    if (!row) {
        throw new Error(`Membership ${membershipId} not found`);
    }
    return row.version;
};
