import { randomBytes, createHash } from 'node:crypto';
import type { Transaction } from 'sequelize';
import { HttpError } from '@launchpad/common';
import { Invitation } from '@/db';
import { sequelize } from '@/db/sequalize';
import { ORG_ROLE, type OrgRole } from '@/types/org-role';
import { normalizeEmail } from '@/utils/account-id';
import { assertOrgsEnabled } from './org-guard';
import { recordAuditEvent } from './audit-log.service';
import { reportOwnerRoleAttempt } from './owner-attempt-signal';
import { revokePendingInvitations } from './pending-invitation-revocation';

const INVITATION_TOKEN_BYTES = 32;
const INVITATION_TTL_MS = 7 * 24 * 60 * 60 * 1000;

export const hashToken = (plaintext: string): string =>
    createHash('sha256').update(plaintext).digest('hex');

export interface IssueInvitationInput {
    organizationId: string;
    email: string;
    role: OrgRole;
    invitedByAccountId: string;
}

export interface IssueInvitationResult {
    invitation: Invitation;
    token: string;
}

export const issueInvitation = async (
    input: IssueInvitationInput,
): Promise<IssueInvitationResult> => {
    assertOrgsEnabled();
    if (input.role === ORG_ROLE.OWNER) {
        reportOwnerRoleAttempt({
            reason: 'owner_role_requested',
            organization_id: input.organizationId,
            actor_account_id: input.invitedByAccountId,
        });
        throw new HttpError(409, 'Cannot invite a member as owner');
    }

    const token = randomBytes(INVITATION_TOKEN_BYTES).toString('base64url');

    const email = normalizeEmail(input.email);
    const invitation = await sequelize.transaction(async (transaction) => {
        await revokePendingInvitations(
            {
                organizationId: input.organizationId,
                emails: [email],
                actorAccountId: input.invitedByAccountId,
            },
            transaction,
        );
        const created = await Invitation.create(
            {
                organization_id: input.organizationId,
                email,
                role: input.role,
                invited_by_account_id: input.invitedByAccountId,
                token_hash: hashToken(token),
                expires_at: new Date(Date.now() + INVITATION_TTL_MS),
            },
            { transaction },
        );
        await recordAuditEvent(transaction, {
            organization_id: input.organizationId,
            actor_account_id: input.invitedByAccountId,
            action: 'invitation.issued',
            target_account_id: null,
            old_role: null,
            new_role: input.role,
        });
        return created;
    });

    return { invitation, token };
};

export const isRedeemable = (invitation: Invitation): boolean =>
    invitation.accepted_at === null &&
    invitation.revoked_at === null &&
    invitation.expires_at.getTime() > Date.now();

export const verifyInvitationToken = async (
    token: string,
    transaction?: Transaction,
): Promise<Invitation | null> => {
    const invitation = await Invitation.findOne({
        where: { token_hash: hashToken(token) },
        ...(transaction ? { transaction, lock: transaction.LOCK.UPDATE } : {}),
    });
    if (!invitation || !isRedeemable(invitation)) return null;
    return invitation;
};

export const revokeInvitation = async (
    invitationId: string,
    organizationId: string,
    actorAccountId: string | null,
): Promise<void> => {
    assertOrgsEnabled();

    await sequelize.transaction(async (transaction) => {
        const invitation = await Invitation.findOne({
            where: {
                id: invitationId,
                organization_id: organizationId,
                accepted_at: null,
                revoked_at: null,
            },
            transaction,
            lock: transaction.LOCK.UPDATE,
        });
        if (!invitation) {
            throw new HttpError(404, 'Invitation not found or already used');
        }

        invitation.revoked_at = new Date();
        await invitation.save({ transaction });
        await recordAuditEvent(transaction, {
            organization_id: invitation.organization_id,
            actor_account_id: actorAccountId,
            action: 'invitation.revoked',
            target_account_id: null,
            old_role: invitation.role,
            new_role: null,
        });
    });
};
