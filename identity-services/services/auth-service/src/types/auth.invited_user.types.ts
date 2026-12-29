export enum USER_ROLE {
    ADMIN = 'admin',
    USER = 'user',
    GUEST = 'guest',
    SUPER_ADMIN = 'super_admin',
}

export interface InvitedUserRegisterInput {
    infra_id: string;
    email: string;
    user_name: string;
    password: string;
    role: USER_ROLE;
}

export interface InvitedUserLoginInput {
    email: string;
    password: string;
    infra_id?: string;
}

export interface AuthenticateUserInput {
    email: string;
    otp: string;
    newPassword?: string;
}

export interface UserData {
    id: string;
    email: string;
    user_name: string;
    role: USER_ROLE;
    roles?: Record<string, USER_ROLE>;
    infra_id: string[];
    createdAt: string;
    profile_url?: string;
}

export interface AuthTokens {
    accessToken: string;
    refreshToken: string;
}

export interface AuthResponse extends AuthTokens {
    user: UserData;
    access_token?: string;
    refresh_token?: string;
}

export interface InvitedUserForgotPasswordInput {
    email: string;
    infra_id?: string;
}

export interface InvitedUserVerifyResetOtpInput {
    email: string;
    otp: string;
}

export interface InvitedUserResetPasswordInput {
    reset_token: string;
    new_password: string;
}

export interface InvitedUserUpdatePasswordInput {
    user_id: string;
    old_password: string;
    new_password: string;
    org_id?: string;
    account_id?: string;
    auth_time?: number;
}
