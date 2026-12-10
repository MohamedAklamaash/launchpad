import { HttpError } from '@launchpad/common';
import type { Transaction } from 'sequelize';
import { Membership, Organization } from '@/db';
import { ORG_ROLE, type OrgRole } from '@/types/org-role';

export const MANAGER_ROLES: readonly OrgRole[] = [ORG_ROLE.OWNER, ORG_ROLE.ADMIN];

export const lockManagerActor = async (
    organizationId: string,
    actorAccountId: string,
    transaction: Transaction,
): Promise<OrgRole> => {
    const organization = await Organization.findByPk(organizationId, {
        transaction,
        lock: transaction.LOCK.UPDATE,
    });
    if (!organization) throw new HttpError(404, 'Organization not found');

    const actor = await Membership.findOne({
        where: { organization_id: organizationId, account_id: actorAccountId, removed_at: null },
        transaction,
        lock: transaction.LOCK.UPDATE,
    });
    if (!actor) throw new HttpError(404, 'Organization not found');
    if (!MANAGER_ROLES.includes(actor.role)) {
        throw new HttpError(403, 'Only an owner or admin can do this');
    }
    return actor.role;
};

export type ActorStanding = OrgRole | 'self' | 'system';

export const actorStandingFor = (
    lockedRole: OrgRole | undefined,
    actorAccountId: string | null,
    targetAccountId: string,
): ActorStanding | null => {
    if (lockedRole) return lockedRole;
    if (actorAccountId === null) return 'system';
    return actorAccountId === targetAccountId ? 'self' : null;
};

export const assertOwnerForAdminChange = (
    standing: ActorStanding | null,
    affectedRoles: readonly OrgRole[],
): void => {
    if (standing === ORG_ROLE.OWNER || standing === 'self' || standing === 'system') return;
    if (affectedRoles.includes(ORG_ROLE.ADMIN)) {
        throw new HttpError(403, 'Only the organization owner can manage admins');
    }
};
