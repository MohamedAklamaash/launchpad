import { createCipheriv, createDecipheriv, createHash, randomBytes } from 'node:crypto';

// At-rest encryption for the GitHub OAuth token in users.metadata.github.token.
// Wire format, shared byte for byte with deployment-services/shared/crypto/github_token.py:
//   enc:v1:<kid>:<base64url(nonce[12] | ciphertext | tag[16])>
// AES-256-GCM, random 96-bit nonce, fixed AAD. kid is the first 8 hex chars of
// sha256(key), so rotation needs no extra config: GITHUB_TOKEN_ENCRYPTION_KEYS is a
// comma list, the first key encrypts and every key decrypts. A value without the
// `enc:` prefix is a legacy plaintext row and is read as-is until resealed.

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

// Derived from a public constant so no key-shaped literal is committed. Anyone can
// recompute it, which is why it is used only for NODE_ENV development/test and refused
// everywhere else.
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
): string => {
    const primary = keys[0];
    if (!primary) throw new GithubTokenCryptoError('no GitHub token encryption key configured');
    const cipher = createCipheriv('aes-256-gcm', primary.key, nonce);
    cipher.setAAD(AAD);
    const body = Buffer.concat([cipher.update(plaintext, 'utf8'), cipher.final()]);
    const blob = Buffer.concat([nonce, body, cipher.getAuthTag()]);
    return `${SEALED_PREFIX}${primary.id}:${blob.toString('base64url')}`;
};

export interface OpenedGithubToken {
    token: string;
    // True for a legacy plaintext value or one sealed under a non-primary key.
    needsReseal: boolean;
}

export const openGithubToken = (value: string, keys: GithubTokenKey[]): OpenedGithubToken => {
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
    decipher.setAAD(AAD);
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

// Process-wide keys, parsed once from the environment. Called at boot (index.ts) so a
// missing or malformed key fails startup instead of the first GitHub login.
export const githubTokenKeys = (): GithubTokenKey[] => {
    activeKeys ??= parseGithubTokenKeys(
        process.env.GITHUB_TOKEN_ENCRYPTION_KEYS,
        process.env.NODE_ENV ?? '',
    );
    return activeKeys;
};

type GithubMetadata = { token?: unknown } & Record<string, unknown>;

// Returns metadata.github with `token` sealed under the primary key. A value already
// sealed under the primary key is kept; legacy plaintext or an older key is resealed.
// `changed` tells the caller whether the row needs a write.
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
