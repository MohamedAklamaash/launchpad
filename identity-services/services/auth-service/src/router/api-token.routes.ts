import {
    Router,
    type NextFunction,
    type Request,
    type RequestHandler,
    type Response,
} from 'express';
import { validateRequest } from '@launchpad/common';
import {
    createTokenSchema,
    introspectSchema,
    tokenIdParamsSchema,
} from '@/schemas/api-token.schema';
import {
    cleanIp,
    type ApiTokenService,
    type SessionCaller,
} from '@/service/api-tokens/api-token.service';
import { ApiTokenError, type TokenScope } from '@/service/api-tokens/api-token.types';
import { bearerTokenFrom } from '@/service/api-tokens/token-secret';
import { getAuthHeader } from '@/utils/auth-header';
import { verifySessionToken } from '@/utils/handle-token';
import { logger } from '@/utils/logger';

export interface ApiTokenRouterOptions {
    enabled: () => boolean;
    verifySession?: (req: Request) => SessionCaller;
}

const sessionFromRequest = (req: Request): SessionCaller => verifySessionToken(getAuthHeader(req));

const clientIp = (req: Request) => cleanIp(req.headers['x-forwarded-for'] as string | undefined);

const sendError = (res: Response, error: ApiTokenError) => {
    if (error.retryAfterSeconds) res.set('Retry-After', String(error.retryAfterSeconds));
    res.status(error.statusCode).json({ message: error.message, code: error.code });
};

const guarded =
    (handler: (req: Request, res: Response) => Promise<unknown>): RequestHandler =>
    async (req, res, next: NextFunction) => {
        try {
            await handler(req, res);
        } catch (error) {
            if (error instanceof ApiTokenError) return sendError(res, error);
            if (error instanceof Error && error.name === 'HttpError') return next(error);
            logger.error(
                { err: error instanceof Error ? error.message : 'unknown' },
                'api token request failed',
            );
            sendError(
                res,
                new ApiTokenError(503, 'auth_unavailable', 'Token verification is unavailable'),
            );
        }
    };

export const createApiTokenRouter = (
    service: ApiTokenService,
    options: ApiTokenRouterOptions,
): Router => {
    const router = Router();
    const sessionOf = options.verifySession ?? sessionFromRequest;

    router.use((_req, res, next) => {
        if (!options.enabled())
            return res.status(404).json({ message: 'API tokens are not enabled' });
        next();
    });

    router.get(
        '/',
        guarded(async (req, res) => {
            res.status(200).json(await service.list(sessionOf(req)));
        }),
    );

    router.post(
        '/',
        validateRequest({ body: createTokenSchema }),
        guarded(async (req, res) => {
            res.status(201).json(await service.create(sessionOf(req), req.body, clientIp(req)));
        }),
    );

    router.get(
        '/self',
        guarded(async (req, res) => {
            const secret = bearerTokenFrom(req.headers.authorization);
            if (!secret) throw new ApiTokenError(401, 'token_invalid', 'Invalid API token');
            res.status(200).json(
                await service.describeSelf(secret, {
                    ip: clientIp(req),
                    method: 'GET',
                    path: req.path,
                }),
            );
        }),
    );

    router.post(
        '/introspect',
        validateRequest({ body: introspectSchema }),
        guarded(async (req, res) => {
            const body = req.body as {
                token: string;
                required_scope: TokenScope;
                method: string;
                path: string;
                client_ip?: string;
            };
            const claims = await service.introspect(body.token, body.required_scope, {
                ip: cleanIp(body.client_ip),
                method: body.method.toUpperCase(),
                path: body.path.split('?')[0]!.slice(0, 256),
            });
            res.status(200).json({ claims });
        }),
    );

    router.delete(
        '/:id',
        validateRequest({ params: tokenIdParamsSchema }),
        guarded(async (req, res) => {
            await service.revoke(sessionOf(req), req.params.id as string, clientIp(req));
            res.status(204).send();
        }),
    );

    return router;
};
