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

export const getForgotPasswordTemplate = (otp: string, userName: string): string =>
    getForgotPasswordEmail(otp, userName).html;
