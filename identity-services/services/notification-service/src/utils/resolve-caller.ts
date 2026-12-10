import { Request } from 'express';
import jwt from 'jsonwebtoken';
import { HttpError } from '@launchpad/common';
import { env } from '@/config/env';

export interface CallerPayload {
    sub: string;
    email: string;
    user_name: string;
    role: string;
    roles?: Record<string, string>;
    scope?: string;
}

export const resolveCaller = (req: Request): CallerPayload => {
    const authHeader = req.headers.authorization;
    const token = authHeader?.startsWith('Bearer ')
        ? authHeader.slice('Bearer '.length)
        : undefined;
    if (!token) {
        throw new HttpError(401, 'Authorization header with Bearer token is required');
    }

    let payload: CallerPayload;
    try {
        payload = jwt.verify(token, env.JWT_SECRET, { algorithms: ['HS256'] }) as CallerPayload;
    } catch {
        throw new HttpError(401, 'Invalid or expired access token');
    }

    if (payload.scope) {
        throw new HttpError(401, 'This token cannot be used here');
    }

    return payload;
};
