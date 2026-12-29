import { HttpError } from '@launchpad/common';
import { UniqueConstraintError, type Transaction } from 'sequelize';
import { Invitation, Membership, Organization } from '@/db';
import { sequelize } from '@/db/sequalize';
import { ORG_ROLE } from '@/types/org-role';
import { accountIdForEmail, normalizeEmail } from '@/utils/account-id';
import { logger } from '@/utils/logger';
import { linkAccountForVerifiedIdentity } from '@/service/account-link.service';
import { recordAuditEvent } from './audit-log.service';
import { verifyInvitationToken } from './invitation.service';
import { addMemberInTransaction } from './membership.service';
import { enqueueInvitationAccepted } from './org-event-outbox.service';
import { assertOrgsEnabled } from './org-guard';
import { findCredentialRow, type CredentialRow } from './switch-org.service';

export interface AcceptInvitationInput {
    callerId: string;
    token: string;
}

export interface AcceptInvitationResult {
    organization_id: string;
    role: string;
}

const GENERIC_INVALID_MESSAGE =
    'Invitation is invalid, expired, or was issued to a different account';

const invalidInvitation = () => new HttpError(400, GENERIC_INVALID_MESSAGE);

const MANAGER_ROLES: readonly string[] = [ORG_ROLE.OWNER, ORG_ROLE.ADMIN];

const inviterCanStillInvite = async (
    invitation: Invitation,
    transaction: Transaction,
): Promise<boolean> => {
    const inviter = await Membership.findOne({
        where: {
            organization_id: invitation.organization_id,
            account_id: invitation.invited_by_account_id,
            removed_at: null,
        },
        transaction,
        lock: transaction.LOCK.SHARE,
    });
    if (inviter === null || !MANAGER_ROLES.includes(inviter.role)) return false;
    return invitation.role !== ORG_ROLE.ADMIN || inviter.role === ORG_ROLE.OWNER;
};

const PLACEHOLDER_EMAIL_SUFFIXES = ['@users.noreply.github.com', '@github.com'];

const maskEmail = (email: string): string => {
    const [local = '', domain = ''] = normalizeEmail(email).split('@');
    return `${local.slice(0, 1)}***@${domain}`;
};

const emailMismatch = (invitationEmail: string, credentialEmail: string) =>
    new HttpError(400, GENERIC_INVALID_MESSAGE, {
        code: 'invitation_email_mismatch',
        invited_email_hint: maskEmail(invitationEmail),
        signed_in_email_hidden: PLACEHOLDER_EMAIL_SUFFIXES.some((suffix) =>
            normalizeEmail(credentialEmail).endsWith(suffix),
        ),
    });

const requireVerifiedMatchingCredential = (
    credential: CredentialRow | null,
    invitationEmail: string,
): CredentialRow => {
    if (!credential) throw invalidInvitation();
    if (
        credential.email_verified_at === null ||
        normalizeEmail(credential.email) !== invitationEmail
    ) {
        throw emailMismatch(invitationEmail, credential.email);
    }
    return credential;
};

const rejectIfIssuedBeforeRemoval = async (
    invitation: Invitation,
    accountId: string,
    transaction: Transaction,
): Promise<void> => {
    const prior = await Membership.findOne({
        where: { organization_id: invitation.organization_id, account_id: accountId },
        transaction,
    });
    if (prior?.removed_at && invitation.created_at.getTime() <= prior.removed_at.getTime()) {
        throw invalidInvitation();
    }
};

const resolveAccountId = async (
    credential: CredentialRow,
    invitationEmail: string,
    transaction: Transaction,
): Promise<string> => {
    const expected = accountIdForEmail(invitationEmail);
    const linked =
        credential.account_id ??
        (await linkAccountForVerifiedIdentity({
            email: credential.email,
            displayName: credential.user_name,
            table: credential.table,
            rowId: credential.id,
            transaction,
        }));
    if (linked !== expected) {
        logger.warn(
            { credential_id: credential.id },
            'invitation accept declined: credential cannot be linked to the invited account',
        );
        throw new HttpError(409, 'Your account could not be linked - contact support');
    }
    return linked;
};

const runAcceptTransaction = async <T>(work: (transaction: Transaction) => Promise<T>) => {
    try {
        return await sequelize.transaction(work);
    } catch (error) {
        if (error instanceof UniqueConstraintError) {
            throw new HttpError(409, 'Account is already a member of this organization');
        }
        throw error;
    }
};

export const acceptInvitation = async (
    input: AcceptInvitationInput,
): Promise<AcceptInvitationResult> => {
    assertOrgsEnabled();

    const accepted = await runAcceptTransaction(async (transaction) => {
        const invitation = await verifyInvitationToken(input.token, transaction);
        if (!invitation) throw invalidInvitation();

        const credential = requireVerifiedMatchingCredential(
            await findCredentialRow(input.callerId, transaction),
            invitation.email,
        );

        const organization = await Organization.findByPk(invitation.organization_id, {
            transaction,
            lock: transaction.LOCK.SHARE,
        });
        const inviterStillAllowed = await inviterCanStillInvite(invitation, transaction);
        if (!organization || !inviterStillAllowed) throw invalidInvitation();

        const accountId = await resolveAccountId(credential, invitation.email, transaction);
        await rejectIfIssuedBeforeRemoval(invitation, accountId, transaction);
        const membership = await addMemberInTransaction(
            {
                organizationId: invitation.organization_id,
                accountId,
                role: invitation.role,
                actorAccountId: accountId,
            },
            transaction,
        );

        invitation.accepted_at = new Date();
        await invitation.save({ transaction });
        await recordAuditEvent(transaction, {
            organization_id: invitation.organization_id,
            actor_account_id: accountId,
            action: 'invitation.accepted',
            target_account_id: accountId,
            old_role: null,
            new_role: invitation.role,
        });

        await enqueueInvitationAccepted(transaction, {
            organization_id: membership.organization_id,
            account_id: accountId,
            email: invitation.email,
            role: membership.role,
            version: membership.version,
        });

        return { invitation, membership, accountId };
    });

    return {
        organization_id: accepted.membership.organization_id,
        role: accepted.membership.role,
    };
};
