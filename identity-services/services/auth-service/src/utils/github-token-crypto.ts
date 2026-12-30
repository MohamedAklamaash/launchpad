import { createCipheriv, createDecipheriv, createHash, randomBytes } from 'node:crypto';

export const SEALED_PREFIX = 'enc:v1:';
const AAD = Buffer.from('launchpad:github-token:v1', 'utf8');
const NONCE_BYTES = 12;
const TAG_BYTES = 16;
const KEY_BYTES = 32;

export interface GithubTokenKey {
    id: string;
    key: Buffer;
}

export class GithubTokenCryptoError extends Error {}

const keyId = (key: Buffer): string => createHash('sha256').update(key).digest('hex').slice(0, 8);

const toKey = (key: Buffer): GithubTokenKey => ({ id: keyId(key), key });

export const DEV_FALLBACK_KEY = createHash('sha256')
    .update('launchpad-dev-only-github-token-key')
    .digest();

const DEV_ENVS = new Set(['development', 'test']);

const decodeKey = (entry: string): Buffer => {
    const normalized = entry.replace(/-/g, '+').replace(/_/g, '/');
    if (!/^[A-Za-z0-9+/]+={0,2}$/.test(normalized)) {
        throw new GithubTokenCryptoError('GITHUB_TOKEN_ENCRYPTION_KEYS entry is not base64');
    }
    const key = Buffer.from(normalized, 'base64');
    if (key.length !== KEY_BYTES) {
        throw new GithubTokenCryptoError(
            `GITHUB_TOKEN_ENCRYPTION_KEYS entry must decode to ${KEY_BYTES} bytes`,
        );
    }
    return key;
};

export const parseGithubTokenKeys = (
    raw: string | undefined,
    nodeEnv: string,
): GithubTokenKey[] => {
    const entries = (raw ?? '')
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);
    const isDev = DEV_ENVS.has(nodeEnv);
    if (entries.length === 0) {
        if (isDev) return [toKey(DEV_FALLBACK_KEY)];
        throw new GithubTokenCryptoError(
            'GITHUB_TOKEN_ENCRYPTION_KEYS must be set outside NODE_ENV development/test',
        );
    }
    const keys = entries.map((e) => toKey(decodeKey(e)));
    if (!isDev && keys.some((k) => k.key.equals(DEV_FALLBACK_KEY))) {
        throw new GithubTokenCryptoError(
            'GITHUB_TOKEN_ENCRYPTION_KEYS must not include the development fallback key',
        );
    }
    return keys;
};

export const isSealedGithubToken = (value: unknown): value is string =>
    typeof value === 'string' && value.startsWith('enc:');

export const sealGithubToken = (
    plaintext: string,
    keys: GithubTokenKey[],
    nonce: Buffer = randomBytes(NONCE_BYTES),
    aad: Buffer = AAD,
): string => {
    const primary = keys[0];
    if (!primary) throw new GithubTokenCryptoError('no GitHub token encryption key configured');
    const cipher = createCipheriv('aes-256-gcm', primary.key, nonce);
    cipher.setAAD(aad);
    const body = Buffer.concat([cipher.update(plaintext, 'utf8'), cipher.final()]);
    const blob = Buffer.concat([nonce, body, cipher.getAuthTag()]);
    return `${SEALED_PREFIX}${primary.id}:${blob.toString('base64url')}`;
};

export interface OpenedGithubToken {
    token: string;
    needsReseal: boolean;
}

export const openGithubToken = (
    value: string,
    keys: GithubTokenKey[],
    aad: Buffer = AAD,
): OpenedGithubToken => {
    if (!isSealedGithubToken(value)) return { token: value, needsReseal: true };
    if (!value.startsWith(SEALED_PREFIX)) {
        throw new GithubTokenCryptoError('unsupported GitHub token encryption version');
    }
    const [kid, payload, ...rest] = value.slice(SEALED_PREFIX.length).split(':');
    if (!kid || !payload || rest.length > 0) {
        throw new GithubTokenCryptoError('malformed sealed GitHub token');
    }
    const match = keys.find((k) => k.id === kid);
    if (!match)
        throw new GithubTokenCryptoError('no configured key matches the sealed GitHub token');
    const blob = Buffer.from(payload, 'base64url');
    if (blob.length < NONCE_BYTES + TAG_BYTES) {
        throw new GithubTokenCryptoError('malformed sealed GitHub token');
    }
    const decipher = createDecipheriv('aes-256-gcm', match.key, blob.subarray(0, NONCE_BYTES));
    decipher.setAAD(aad);
    decipher.setAuthTag(blob.subarray(blob.length - TAG_BYTES));
    let token: string;
    try {
        token = Buffer.concat([
            decipher.update(blob.subarray(NONCE_BYTES, blob.length - TAG_BYTES)),
            decipher.final(),
        ]).toString('utf8');
    } catch {
        throw new GithubTokenCryptoError('sealed GitHub token failed authentication');
    }
    return { token, needsReseal: match !== keys[0] };
};

let activeKeys: GithubTokenKey[] | undefined;

export const githubTokenKeys = (): GithubTokenKey[] => {
    activeKeys ??= parseGithubTokenKeys(
        process.env.GITHUB_TOKEN_ENCRYPTION_KEYS,
        process.env.NODE_ENV ?? '',
    );
    return activeKeys;
};

type GithubMetadata = { token?: unknown } & Record<string, unknown>;

export const sealGithubMetadata = <T extends GithubMetadata>(
    github: T,
    keys: GithubTokenKey[] = githubTokenKeys(),
): { github: T; changed: boolean } => {
    const value = github.token;
    if (typeof value !== 'string' || value === '') return { github, changed: false };
    const { token, needsReseal } = openGithubToken(value, keys);
    if (!needsReseal) return { github, changed: false };
    return { github: { ...github, token: sealGithubToken(token, keys) }, changed: true };
};

export const sourceTokenAad = (provider: string): Buffer =>
    Buffer.from(`launchpad:source-token:v1:${provider}`, 'utf8');

export const sealSourceToken = (provider: string, plaintext: string): string =>
    sealGithubToken(
        plaintext,
        githubTokenKeys(),
        randomBytes(NONCE_BYTES),
        sourceTokenAad(provider),
    );
