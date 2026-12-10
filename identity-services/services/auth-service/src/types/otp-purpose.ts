export const OTP_PURPOSE = {
    REGISTER: 'register',
    PASSWORD_RESET: 'password-reset',
} as const;

export type OtpPurpose = (typeof OTP_PURPOSE)[keyof typeof OTP_PURPOSE];
