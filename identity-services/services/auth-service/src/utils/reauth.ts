import { HttpError } from '@launchpad/common';
import { env } from '@/config/env';
import type { AccessTokenPayload } from '@/utils/handle-token';

export const REAUTH_ERROR_CODE = 'reauth_required';

const REAUTH_CLOCK_SKEW_SECONDS = 60;

export class ReauthRequiredError extends HttpError {
    readonly code = REAUTH_ERROR_CODE;

    constructor() {
        super(401, 'Please log in again to continue');
    }
}

export const assertRecentAuth = (
    payload: Pick<AccessTokenPayload, 'auth_time'>,
    nowSeconds: number = Date.now() / 1000,
): void => {
    const authTime = payload.auth_time;
    if (typeof authTime !== 'number' || !Number.isFinite(authTime)) throw new ReauthRequiredError();
    const age = nowSeconds - authTime;
    if (age < -REAUTH_CLOCK_SKEW_SECONDS || age > env.EXIT_EXPORT_REAUTH_MAX_AGE_SECONDS) {
        throw new ReauthRequiredError();
    }
};
