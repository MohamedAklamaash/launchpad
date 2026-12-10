import { EventPayload, OutboundEvent } from './event.types.js';

export const ORG_EVENT_EXCHANGE = 'org.events';

export const ORG_CREATED_ROUTING_KEY = 'org.created';
export const ORG_MEMBERSHIP_CHANGED_ROUTING_KEY = 'org.membership.changed';
export const ORG_MEMBERSHIP_REMOVED_ROUTING_KEY = 'org.membership.removed';
export const ORG_INVITATION_ACCEPTED_ROUTING_KEY = 'org.invitation.accepted';

export interface OrgCreatedPayload extends EventPayload {
    organization_id: string;
    owner_account_id: string;
    version: number;
}

export interface OrgMembershipChangedPayload extends EventPayload {
    organization_id: string;
    account_id: string;
    role: string;
    version: number;
    previous_owner_account_id?: string;
    previous_owner_version?: number;
}

export interface OrgMembershipRemovedPayload extends EventPayload {
    organization_id: string;
    account_id: string;
    version: number;
}

export interface OrgInvitationAcceptedPayload extends EventPayload {
    organization_id: string;
    account_id: string;
    email: string;
    role: string;
    version: number;
}

export type OrgCreatedEvent = OutboundEvent<typeof ORG_CREATED_ROUTING_KEY, OrgCreatedPayload>;
export type OrgMembershipChangedEvent = OutboundEvent<
    typeof ORG_MEMBERSHIP_CHANGED_ROUTING_KEY,
    OrgMembershipChangedPayload
>;
export type OrgMembershipRemovedEvent = OutboundEvent<
    typeof ORG_MEMBERSHIP_REMOVED_ROUTING_KEY,
    OrgMembershipRemovedPayload
>;
export type OrgInvitationAcceptedEvent = OutboundEvent<
    typeof ORG_INVITATION_ACCEPTED_ROUTING_KEY,
    OrgInvitationAcceptedPayload
>;
