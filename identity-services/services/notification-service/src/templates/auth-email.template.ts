import { renderEmail, type RenderedEmail } from './layout';

export const getAuthEmail = (url: string, userName: string): RenderedEmail =>
    renderEmail({
        preheader: 'Confirm your email to activate your Launchpad account.',
        heading: 'Activate your Launchpad account',
        tone: 'neutral',
        greeting: `Hi ${userName || 'there'},`,
        intro: [
            "You've been invited to Launchpad. Confirm your email address to activate your account and start deploying to your own cloud account.",
        ],
        cta: { label: 'Activate account', url },
        notes: [
            'This link can be used once and expires shortly.',
            "If you didn't expect this invitation, you can ignore this email. No account is created until you confirm.",
        ],
        reason: 'You received this email because someone invited this address to Launchpad.',
    });

export const getAuthEmailTemplate = (url: string, userName: string): string =>
    getAuthEmail(url, userName).html;
