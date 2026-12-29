import jwt, { type Secret, type SignOptions } from 'jsonwebtoken';
import { env } from '@/config/env';
import { HttpError } from '@launchpad/common';

const ACCESS_TOKEN: Secret = env.JWT_SECRET;
const REFRESH_TOKEN: Secret = env.JWT_REFRESH_SECRET;
const ACCESS_OPTIONS: SignOptions = {
    expiresIn: env.JWT_EXPIRES_IN as SignOptions['expiresIn'],
};
const REFRESH_OPTIONS: SignOptions = {
    expiresIn: env.JWT_REFRESH_EXPIRES_IN as SignOptions['expiresIn'],
};

export interface RefreshTokenPayload {
    sub: string;
    tokenId: string;
    auth_time?: number;
}

export interface AccessTokenPayload {
    sub: string;
    email: string;
    user_name: string;
    role: string;
    roles?: Record<string, string>;
    scope?: string;
    pwf?: string;
    auth_time?: number;
    org_id?: string;
    account_id?: string;
}

export const signAccessToken = (payload: AccessTokenPayload, expiresIn?: string): string => {
    const options: SignOptions = expiresIn
        ? { ...ACCESS_OPTIONS, expiresIn: expiresIn as SignOptions['expiresIn'] }
        : ACCESS_OPTIONS;
    return jwt.sign(payload, ACCESS_TOKEN, options);
};

export const verifyAccessToken = (token: string): AccessTokenPayload => {
    try {
        return jwt.verify(token, ACCESS_TOKEN, { algorithms: ['HS256'] }) as AccessTokenPayload;
    } catch {
        throw new HttpError(401, 'Invalid access token');
    }
};

export const verifySessionToken = (token: string): AccessTokenPayload => {
    const payload = verifyAccessToken(token);
    if (payload.scope) {
        throw new HttpError(401, 'This token cannot be used as a session credential');
    }
    return payload;
};

export const signRefreshToken = (payload: RefreshTokenPayload): string => {
    return jwt.sign(payload, REFRESH_TOKEN, REFRESH_OPTIONS);
};

export const verifyRefreshToken = (payload: string): RefreshTokenPayload => {
    try {
        return jwt.verify(payload, REFRESH_TOKEN, { algorithms: ['HS256'] }) as RefreshTokenPayload;
    } catch {
        throw new HttpError(401, 'Invalid refresh token');
    }
};
