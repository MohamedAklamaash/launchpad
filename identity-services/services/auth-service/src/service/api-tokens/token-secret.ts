import { createHash, randomBytes, timingSafeEqual } from 'node:crypto';

export const TOKEN_PREFIX = 'lpt_';
const TOKEN_PATTERN = /^lpt_[A-Za-z0-9_-]{43}$/;
const DISPLAY_PREFIX_LENGTH = TOKEN_PREFIX.length + 8;

export const generateTokenSecret = (): string =>
    `${TOKEN_PREFIX}${randomBytes(32).toString('base64url')}`;

export const hashTokenSecret = (secret: string): string =>
    createHash('sha256').update(secret).digest('hex');

export const looksLikeToken = (value: string): boolean => TOKEN_PATTERN.test(value);

export const displayPrefix = (secret: string): string => secret.slice(0, DISPLAY_PREFIX_LENGTH);

export const hashesMatch = (storedHash: string, presentedHash: string): boolean => {
    const stored = Buffer.from(storedHash, 'utf8');
    const presented = Buffer.from(presentedHash, 'utf8');
    return stored.length === presented.length && timingSafeEqual(stored, presented);
};

export const bearerTokenFrom = (header: string | undefined): string | null => {
    if (!header) return null;
    const [scheme, value, extra] = header.split(' ');
    if (scheme !== 'Bearer' || !value || extra !== undefined) return null;
    return value;
};
