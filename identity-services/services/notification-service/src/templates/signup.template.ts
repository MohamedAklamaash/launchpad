import { renderEmail, type RenderedEmail } from './layout';

export const getSignupVerificationEmail = (otp: string, userName: string): RenderedEmail =>
    renderEmail({
        preheader: 'Your Launchpad verification code.',
        heading: 'Confirm your email',
        tone: 'neutral',
        greeting: `Hi ${userName || 'there'},`,
        intro: [
            'Use the code below to finish creating your Launchpad account. You choose your password on the same screen.',
        ],
        code: { label: 'Verification code', value: otp },
        notes: [
            'The code expires in 10 minutes and works once. Never share it: Launchpad staff will never ask for it.',
            "If you didn't start this sign-up, you can ignore this email. No account is created until the code is used.",
        ],
        reason: 'You received this email because this address was used to sign up for Launchpad.',
    });

const joinMethods = (methods: string[]): string => {
    if (methods.length <= 1) return methods[0] ?? '';
    return `${methods.slice(0, -1).join(', ')} or ${methods[methods.length - 1]}`;
};

export const getSignupExistingAccountEmail = (
    userName: string,
    methods: string[],
    signInUrl: string,
): RenderedEmail =>
    renderEmail({
        preheader: 'Someone tried to sign up with your email.',
        heading: 'You already have a Launchpad account',
        tone: 'neutral',
        greeting: `Hi ${userName || 'there'},`,
        intro: [
            'Someone tried to sign up for Launchpad with this email address, which already has an account or a pending invitation.',
            methods.length > 0
                ? `Sign in with ${joinMethods(methods)} instead. If you forgot your password, use "Forgot your password?" on the sign-in page.`
                : 'Sign in from the link in your invitation email, or use "Forgot your password?" on the sign-in page.',
        ],
        cta: { label: 'Go to sign in', url: signInUrl },
        notes: [
            "If this wasn't you, you can ignore this email. Nothing about your account changed.",
        ],
        reason: 'You received this email because this address was used to sign up for Launchpad.',
    });
