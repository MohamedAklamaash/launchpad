import { sanitizeDisplayName } from '@launchpad/common';
import { renderEmail, type RenderedEmail } from './layout';

export { sanitizeDisplayName };

const ROLE_LABELS: Record<string, string> = {
    admin: 'Admin',
    developer: 'Developer',
    viewer: 'Viewer',
};

export const getInvitationSubject = (organizationName: string): string => {
    const name = sanitizeDisplayName(organizationName) || 'a team';
    return `You've been invited to join ${name} on Launchpad`;
};

export const buildInvitationAcceptUrl = (
    dashboardUrl: string,
    token: string,
): string | undefined => {
    let base: URL;
    try {
        base = new URL(dashboardUrl);
    } catch {
        return undefined;
    }
    if (base.protocol !== 'https:' && base.protocol !== 'http:') return undefined;
    const link = new URL('/invitations/accept', base.origin);
    link.hash = `token=${encodeURIComponent(token)}`;
    return link.toString();
};

export interface InvitationTemplateInput {
    organizationName: string;
    inviterName: string;
    role: string;
    expiresAt: Date;
    acceptUrl: string;
}

export const getInvitationEmail = (input: InvitationTemplateInput): RenderedEmail => {
    const organization = sanitizeDisplayName(input.organizationName) || 'a team';
    const inviter = sanitizeDisplayName(input.inviterName) || 'A teammate';
    const role = ROLE_LABELS[input.role] ?? 'Member';

    return renderEmail({
        preheader: `${inviter} invited you to join ${organization} on Launchpad.`,
        heading: `Join ${organization} on Launchpad`,
        tone: 'neutral',
        intro: [
            [
                inviter,
                ' invited you to join ',
                { b: organization },
                ' on Launchpad as ',
                { b: role },
                '.',
            ],
        ],
        facts: [
            { label: 'Organization', value: organization },
            { label: 'Role', value: role },
            { label: 'Invitation expires', value: input.expiresAt.toUTCString() },
        ],
        cta: { label: 'Accept invitation', url: input.acceptUrl },
        notes: [
            'Sign in with the email address this invitation was sent to, then accept. The invitation can be used once.',
            "If you didn't expect it, you can ignore this email. Nothing happens until it is accepted.",
        ],
        reason: 'You received this email because a Launchpad organization invited this address.',
    });
};

export const getInvitationTemplate = (input: InvitationTemplateInput): string =>
    getInvitationEmail(input).html;
