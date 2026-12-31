import { Router } from 'express';
import { validateRequest } from '@launchpad/common';
import {
    AcceptInvitation,
    ChangeMemberRole,
    CreateInvitation,
    CreateOrganization,
    ListAuditEvents,
    ListInvitations,
    ListMembers,
    ListMyOrganizations,
    RemoveMember,
    RenameOrganization,
    RevokeInvitation,
    TransferOwnership,
} from '@/controllers/organization.controller';
import { auditQuerySchema } from '@/schemas/audit-event.schema';
import { requireOrgsEnabled } from '@/middleware/orgs-enabled.middleware';
import {
    acceptInvitationSchema,
    changeMemberRoleSchema,
    createInvitationSchema,
    orgInvitationParamsSchema,
    orgMemberParamsSchema,
    orgParamsSchema,
    organizationNameSchema,
    transferOwnershipSchema,
} from '@/schemas/organization.schema';

export const organizationRouter: Router = Router();
export const invitationRouter: Router = Router();

organizationRouter.use(requireOrgsEnabled);
invitationRouter.use(requireOrgsEnabled);

organizationRouter.get('/', ListMyOrganizations);
organizationRouter.post('/', validateRequest({ body: organizationNameSchema }), CreateOrganization);

organizationRouter.patch(
    '/:id',
    validateRequest({ params: orgParamsSchema, body: organizationNameSchema }),
    RenameOrganization,
);

organizationRouter.get('/:id/members', validateRequest({ params: orgParamsSchema }), ListMembers);
organizationRouter.patch(
    '/:id/members/:accountId',
    validateRequest({ params: orgMemberParamsSchema, body: changeMemberRoleSchema }),
    ChangeMemberRole,
);
organizationRouter.delete(
    '/:id/members/:accountId',
    validateRequest({ params: orgMemberParamsSchema }),
    RemoveMember,
);

organizationRouter.post(
    '/:id/invitations',
    validateRequest({ params: orgParamsSchema, body: createInvitationSchema }),
    CreateInvitation,
);
organizationRouter.get(
    '/:id/invitations',
    validateRequest({ params: orgParamsSchema }),
    ListInvitations,
);

organizationRouter.get(
    '/:id/audit-events',
    validateRequest({ params: orgParamsSchema, query: auditQuerySchema }),
    ListAuditEvents,
);

organizationRouter.delete(
    '/:id/invitations/:invitationId',
    validateRequest({ params: orgInvitationParamsSchema }),
    RevokeInvitation,
);

organizationRouter.post(
    '/:id/transfer-ownership',
    validateRequest({ params: orgParamsSchema, body: transferOwnershipSchema }),
    TransferOwnership,
);

invitationRouter.post(
    '/accept',
    validateRequest({ body: acceptInvitationSchema }),
    AcceptInvitation,
);
