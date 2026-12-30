import { EventPayload, OutboundEvent } from './event.types.js';

export const AUTH_EVENT_EXCHANGE = 'auth.events';
export const AUTH_USER_REGISTERED_ROUTING_KEY = 'auth.user.registered';
export const NOTIFICATION_EVENT_QUEUE = 'notification-event';
export const AUTHENTICATE_INVITED_USER_EVENT = 'authenticate-invited-user';
export const FORGOT_PASSWORD_EVENT = 'forgot-password-event';
export const SIGNUP_VERIFICATION_EVENT = 'signup-verification-event';
export const SIGNUP_EXISTING_ACCOUNT_EVENT = 'signup-existing-account-event';
export const INFRA_NOTIFICATION_EVENT = 'infra-notification-event';
export const ORG_INVITATION_EMAIL_EVENT = 'org-invitation-email-event';

export interface OrgInvitationEmailJob {
    email: string;
    token: string;
    organization_name: string;
    inviter_name: string;
    role: string;
    expires_at: string;
}

export interface AuthSourceConnection {
    provider: string;
    base_url: string;
    account_label: string;
    sealed_token: string;
    sealed_refresh_token: string | null;
    expires_at: string | null;
    scope: string | null;
}

export interface AuthUserRegisteredPayload extends EventPayload {
    id: string;
    email: string;
    user_name: string;
    created_at: Date;
    infra_id: string[];
    role: string;
    roles?: Record<string, string>;
    profile_url?: string;
    updated_at: Date;
    metadata?: Record<string, unknown>;
    invited_by?: string;
    source_connections?: AuthSourceConnection[];
}

export type AuthRegisteredEvent = OutboundEvent<
    typeof AUTH_USER_REGISTERED_ROUTING_KEY,
    AuthUserRegisteredPayload
>;
