import { Organization, Membership } from '@/db';
import { sequelize } from '@/db/sequalize';
import { ORG_ROLE } from '@/types/org-role';
import { assertOrgsEnabled } from './org-guard';
import { recordAuditEvent } from './audit-log.service';
import { enqueueOrgCreated } from './org-event-outbox.service';

export interface CreateOrganizationInput {
    ownerAccountId: string;
    name: string;
    actorAccountId?: string | null;
    id?: string;
}

export interface CreateOrganizationResult {
    organization: Organization;
    membership: Membership;
}

export const createOrganization = async (
    input: CreateOrganizationInput,
): Promise<CreateOrganizationResult> => {
    assertOrgsEnabled();

    const result = await sequelize.transaction(async (transaction) => {
        const organization = await Organization.create(
            { id: input.id, owner_account_id: input.ownerAccountId, name: input.name },
            { transaction },
        );
        const membership = await Membership.create(
            {
                organization_id: organization.id,
                account_id: input.ownerAccountId,
                role: ORG_ROLE.OWNER,
            },
            { transaction },
        );
        await recordAuditEvent(transaction, {
            organization_id: organization.id,
            actor_account_id: input.actorAccountId ?? null,
            action: 'organization.created',
            target_account_id: input.ownerAccountId,
            old_role: null,
            new_role: ORG_ROLE.OWNER,
        });
        await enqueueOrgCreated(transaction, {
            organization_id: organization.id,
            owner_account_id: organization.owner_account_id,
            version: membership.version,
        });
        return { organization, membership };
    });

    return result;
};
