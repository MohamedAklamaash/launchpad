import { HttpError } from '@launchpad/common';
import { verifySessionToken, verifyRefreshToken } from '@/utils/handle-token';

const sessionSubjectOrUndefined = (token: string): string | undefined => {
    try {
        return verifySessionToken(token).sub;
    } catch {
        return undefined;
    }
};

export const resolveRevokeCallerId = (
    authHeader: string | undefined,
    refreshToken: string | undefined,
): string => {
    const accessToken = authHeader?.split(' ')[1];
    const accessSubject = accessToken ? sessionSubjectOrUndefined(accessToken) : undefined;
    if (accessSubject !== undefined) return accessSubject;

    if (refreshToken) {
        try {
            return verifyRefreshToken(refreshToken).sub;
        } catch {
            throw new HttpError(401, 'Invalid refresh token');
        }
    }

    throw new HttpError(401, 'Authorization header or refreshToken is required');
};
