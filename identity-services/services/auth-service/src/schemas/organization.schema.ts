import { z } from '@launchpad/common';
import { ORG_ROLE_VALUES } from '@/types/org-role';

export const orgParamsSchema = z.object({
    id: z.uuid(),
});

export const orgInvitationParamsSchema = z.object({
    id: z.uuid(),
    invitationId: z.uuid(),
});

export const orgMemberParamsSchema = z.object({
    id: z.uuid(),
    accountId: z.uuid(),
});

const ORG_NAME_INPUT_MAX = 200;
export const organizationNameSchema = z.strictObject({
    name: z.string().min(1).max(ORG_NAME_INPUT_MAX),
});

export const changeMemberRoleSchema = z.strictObject({
    role: z.enum(ORG_ROLE_VALUES),
});

export const transferOwnershipSchema = z.object({
    new_owner_account_id: z.uuid(),
});

export const createInvitationSchema = z.object({
    email: z.email().max(254),
    role: z.enum(ORG_ROLE_VALUES),
});

export const acceptInvitationSchema = z.object({
    token: z.string().regex(/^[A-Za-z0-9_-]{43}$/),
});
