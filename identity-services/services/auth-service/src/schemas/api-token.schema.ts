import { z } from '@launchpad/common';
import { MAX_EXPIRY_DAYS, TOKEN_SCOPES } from '@/service/api-tokens/api-token.types';

const uuid = z.uuid().transform((value) => value.toLowerCase());

export const createTokenSchema = z.strictObject({
    name: z
        .string()
        .trim()
        .min(1)
        .max(64)
        .regex(/^[\p{L}\p{N} ._:/@()-]+$/u, 'Name has unsupported characters'),
    scope: z.enum(TOKEN_SCOPES),
    org_id: uuid.optional(),
    expires_in_days: z.number().int().min(1).max(MAX_EXPIRY_DAYS).optional(),
});

export const tokenIdParamsSchema = z.strictObject({ id: uuid });

export const introspectSchema = z.strictObject({
    token: z.string().min(1).max(128),
    required_scope: z.enum(TOKEN_SCOPES),
    method: z.string().min(3).max(8),
    path: z.string().min(1).max(512),
    client_ip: z.string().max(64).optional(),
});
