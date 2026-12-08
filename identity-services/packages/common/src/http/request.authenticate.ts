import { timingSafeEqual } from 'node:crypto';
import { NextFunction, Request, Response } from 'express';
import { HttpError } from '../errors/http.error.js';
import { type RequestHandler } from 'express';

const DEFAULT_HEADER_NAME = 'X-INTERNAL-TOKEN';

interface ReqOptions {
    exemptPaths?: string[];
    headerName?: string;
}

const stripTrailingSlash = (path: string): string =>
    path.length > 1 && path.endsWith('/') ? path.slice(0, -1) : path;

const tokensMatch = (expected: string, provided: string): boolean => {
    const expectedBuf = Buffer.from(expected);
    const providedBuf = Buffer.from(provided);
    if (expectedBuf.length !== providedBuf.length) {
        return false;
    }
    return timingSafeEqual(expectedBuf, providedBuf);
};

export const CreateInternalAuthMiddleware = (
    expectedToken: string,
    options: ReqOptions,
): RequestHandler => {
    const exemptPaths = new Set((options.exemptPaths ?? []).map(stripTrailingSlash));
    const headerName = options.headerName?.toLowerCase() ?? DEFAULT_HEADER_NAME.toLowerCase();

    return (req: Request, _res: Response, next: NextFunction) => {
        if (exemptPaths.has(stripTrailingSlash(req.path))) {
            next();
            return;
        }

        const providedToken = req.headers[headerName];
        const token = Array.isArray(providedToken) ? providedToken[0] : providedToken;

        if (typeof token !== 'string' || !expectedToken || !tokensMatch(expectedToken, token)) {
            console.error(`[InternalAuth] Mismatch on path: ${req.path}`);
            console.error(`[InternalAuth] Provided: ${token ? 'present' : 'missing'}`);

            next(
                new HttpError(401, 'Unauthorized in Internal middleware', {
                    message: 'Internal token mismatch with expected token',
                }),
            );
            return;
        }
        next();
    };
};
