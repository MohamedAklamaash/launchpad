import { renderEmail, type RenderedEmail } from './layout';

export const getForgotPasswordEmail = (otp: string, userName: string): RenderedEmail =>
    renderEmail({
        preheader: 'Your Launchpad password reset code.',
        heading: 'Reset your password',
        tone: 'neutral',
        greeting: `Hi ${userName || 'there'},`,
        intro: ['Use the code below to reset your Launchpad password.'],
        code: { label: 'Reset code', value: otp },
        notes: [
            'The code expires shortly and can be used once. Never share it: Launchpad staff will never ask for it.',
            "If you didn't request a password reset, you can ignore this email. Your password stays the same.",
        ],
        reason: 'You received this email because a password reset was requested for your Launchpad account.',
    });

const joinProviders = (providers: string[]): string =>
    providers.length > 1 ? providers.join(' or ') : (providers[0] ?? 'GitHub');

export const getGithubOnlyPasswordEmail = (
    userName: string,
    signInUrl: string,
    providers: string[] = ['GitHub'],
): RenderedEmail => {
    const via = joinProviders(providers);
    return renderEmail({
        preheader: `This Launchpad account signs in with ${via}.`,
        heading: 'This account has no password',
        tone: 'neutral',
        greeting: `Hi ${userName || 'there'},`,
        intro: [
            `Someone asked to reset the password for this email address. This Launchpad account signs in with ${via}, so there is no password to reset.`,
        ],
        cta: { label: 'Go to sign in', url: signInUrl },
        notes: [
            "If you didn't ask for this, you can ignore this email. Nothing about your account changed.",
        ],
        reason: 'You received this email because a password reset was requested for your Launchpad account.',
    });
};

export const getForgotPasswordTemplate = (otp: string, userName: string): string =>
    getForgotPasswordEmail(otp, userName).html;
