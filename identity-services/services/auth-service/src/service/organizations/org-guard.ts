import { HttpError } from '@launchpad/common';
import { env } from '@/config/env';

export const assertOrgsEnabled = (): void => {
    if (!env.ORGS_ENABLED) {
        throw new HttpError(404, 'Organizations are not enabled');
    }
};
