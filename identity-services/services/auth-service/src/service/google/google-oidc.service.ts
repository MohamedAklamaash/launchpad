import crypto, { createPublicKey, type JsonWebKeyInput } from 'node:crypto';
import jwt, { type JwtPayload } from 'jsonwebtoken';
import { env } from '@/config/env';
import { googleHttpClient } from '@/utils/http-client';
import { deriveFromState } from '@/utils/oauth-state';
import { logger } from '@/utils/logger';

const GOOGLE_DISCOVERY_URL = 'https://accounts.google.com/.well-known/openid-configuration';
const GOOGLE_ISSUERS: [string, ...string[]] = [
    'https://accounts.google.com',
    'accounts.google.com',
];
const METADATA_TTL_MS = 60 * 60 * 1000;
const CLOCK_TOLERANCE_SECONDS = 30;

export type GoogleFailure =
    'google_unavailable' | 'google_email_unverified' | 'oauth_failed' | 'oauth_state';

export class GoogleSignInError extends Error {
    constructor(
        public readonly code: GoogleFailure,
        message: string,
    ) {
        super(message);
    }
}

export interface GoogleIdentity {
    sub: string;
    email: string;
    name: string | null;
    picture: string | null;
}

interface DiscoveryDocument {
    issuer: string;
    authorization_endpoint: string;
    token_endpoint: string;
    jwks_uri: string;
}

interface Jwk {
    kid?: string;
    kty?: string;
    n?: string;
    e?: string;
}

let discoveryCache: { value: DiscoveryDocument; fetchedAt: number } | undefined;
let jwksCache: { keys: Jwk[]; fetchedAt: number } | undefined;

export const resetGoogleCaches = (): void => {
    discoveryCache = undefined;
    jwksCache = undefined;
};

export const googleSignInConfigured = (): boolean =>
    env.GOOGLE_SIGNIN_ENABLED && Boolean(env.GOOGLE_CLIENT_ID) && Boolean(env.GOOGLE_CLIENT_SECRET);

export const warnIfGoogleMisconfigured = (): void => {
    if (env.GOOGLE_SIGNIN_ENABLED && !googleSignInConfigured()) {
        logger.error(
            'GOOGLE_SIGNIN_ENABLED is on but GOOGLE_CLIENT_ID or GOOGLE_CLIENT_SECRET is not set: Google sign-in stays off until both are set',
        );
    }
};

const requireConfigured = (): { clientId: string; clientSecret: string } => {
    if (!googleSignInConfigured() || !env.GOOGLE_CLIENT_ID || !env.GOOGLE_CLIENT_SECRET) {
        throw new GoogleSignInError('google_unavailable', 'Google sign-in is not configured');
    }
    return { clientId: env.GOOGLE_CLIENT_ID, clientSecret: env.GOOGLE_CLIENT_SECRET };
};

const isUsableEndpoint = (value: unknown): value is string => {
    if (typeof value !== 'string') return false;
    try {
        const url = new URL(value);
        return env.GOOGLE_DISCOVERY_URL !== undefined || url.protocol === 'https:';
    } catch {
        return false;
    }
};

const loadDiscovery = async (): Promise<DiscoveryDocument> => {
    if (discoveryCache && Date.now() - discoveryCache.fetchedAt < METADATA_TTL_MS) {
        return discoveryCache.value;
    }
    const res = await googleHttpClient.get<Partial<DiscoveryDocument>>(
        env.GOOGLE_DISCOVERY_URL ?? GOOGLE_DISCOVERY_URL,
    );
    const doc = res.data;
    if (
        typeof doc.issuer !== 'string' ||
        !isUsableEndpoint(doc.authorization_endpoint) ||
        !isUsableEndpoint(doc.token_endpoint) ||
        !isUsableEndpoint(doc.jwks_uri)
    ) {
        throw new GoogleSignInError('google_unavailable', 'Google discovery document is invalid');
    }
    discoveryCache = { value: doc as DiscoveryDocument, fetchedAt: Date.now() };
    return discoveryCache.value;
};

const loadJwks = async (forceRefresh: boolean): Promise<Jwk[]> => {
    if (!forceRefresh && jwksCache && Date.now() - jwksCache.fetchedAt < METADATA_TTL_MS) {
        return jwksCache.keys;
    }
    const { jwks_uri } = await loadDiscovery();
    const res = await googleHttpClient.get<{ keys?: Jwk[] }>(jwks_uri);
    if (!Array.isArray(res.data.keys)) {
        throw new GoogleSignInError('google_unavailable', 'Google signing keys are unavailable');
    }
    jwksCache = { keys: res.data.keys, fetchedAt: Date.now() };
    return jwksCache.keys;
};

const signingKeyFor = async (kid: string | undefined): Promise<crypto.KeyObject> => {
    const find = (keys: Jwk[]) => keys.find((k) => k.kid === kid && k.kty === 'RSA');
    const jwk = find(await loadJwks(false)) ?? find(await loadJwks(true));
    if (!kid || !jwk) throw new GoogleSignInError('oauth_failed', 'Unknown ID token signing key');
    return createPublicKey({ key: jwk as JsonWebKeyInput['key'], format: 'jwk' });
};

const sha256Challenge = (verifier: string): string =>
    crypto.createHash('sha256').update(verifier).digest('base64url');

export const buildGoogleAuthUrl = async (state: string): Promise<string> => {
    const { clientId } = requireConfigured();
    const { authorization_endpoint } = await loadDiscovery();
    const params = new URLSearchParams({
        client_id: clientId,
        redirect_uri: env.GOOGLE_REDIRECT_URI,
        response_type: 'code',
        scope: 'openid email profile',
        state,
        nonce: deriveFromState(state, 'nonce'),
        code_challenge: sha256Challenge(deriveFromState(state, 'pkce-verifier')),
        code_challenge_method: 'S256',
        prompt: 'select_account',
    });
    return `${authorization_endpoint}?${params.toString()}`;
};

const exchangeCode = async (code: string, state: string): Promise<string> => {
    const { clientId, clientSecret } = requireConfigured();
    const { token_endpoint } = await loadDiscovery();
    const body = new URLSearchParams({
        grant_type: 'authorization_code',
        code,
        client_id: clientId,
        client_secret: clientSecret,
        redirect_uri: env.GOOGLE_REDIRECT_URI,
        code_verifier: deriveFromState(state, 'pkce-verifier'),
    });
    const res = await googleHttpClient.post<{ id_token?: string }>(token_endpoint, body, {
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    });
    if (typeof res.data.id_token !== 'string' || res.data.id_token === '') {
        throw new GoogleSignInError('oauth_failed', 'Google returned no ID token');
    }
    return res.data.id_token;
};

const equalStrings = (a: string, b: string): boolean => {
    const left = Buffer.from(a);
    const right = Buffer.from(b);
    return left.length === right.length && crypto.timingSafeEqual(left, right);
};

const isVerifiedClaim = (value: unknown): boolean => value === true || value === 'true';

const optionalString = (value: unknown): string | null =>
    typeof value === 'string' && value.trim() !== '' ? value : null;

const googlePicture = (value: unknown): string | null => {
    const candidate = optionalString(value);
    if (!candidate) return null;
    try {
        const url = new URL(candidate);
        return url.protocol === 'https:' && url.hostname.endsWith('.googleusercontent.com')
            ? candidate
            : null;
    } catch {
        return null;
    }
};

export const verifyGoogleIdToken = async (
    idToken: string,
    expectedNonce: string,
): Promise<GoogleIdentity> => {
    const { clientId } = requireConfigured();
    const { issuer } = await loadDiscovery();
    const decoded = jwt.decode(idToken, { complete: true });
    if (!decoded || decoded.header.alg !== 'RS256') {
        throw new GoogleSignInError('oauth_failed', 'ID token is not RS256');
    }
    const key = await signingKeyFor(decoded.header.kid);
    let claims: JwtPayload;
    try {
        claims = jwt.verify(idToken, key, {
            algorithms: ['RS256'],
            audience: clientId,
            issuer: env.GOOGLE_DISCOVERY_URL ? [issuer] : GOOGLE_ISSUERS,
            clockTolerance: CLOCK_TOLERANCE_SECONDS,
        }) as JwtPayload;
    } catch (error) {
        logger.warn({ reason: (error as Error).message }, 'Google ID token rejected');
        throw new GoogleSignInError('oauth_failed', 'ID token failed verification');
    }
    if (typeof claims.nonce !== 'string' || !equalStrings(claims.nonce, expectedNonce)) {
        throw new GoogleSignInError('oauth_state', 'ID token nonce does not match');
    }
    const email = optionalString(claims.email);
    if (!claims.sub || !email) {
        throw new GoogleSignInError('oauth_failed', 'ID token has no subject or email');
    }
    if (!isVerifiedClaim(claims.email_verified)) {
        throw new GoogleSignInError('google_email_unverified', 'Google email is not verified');
    }
    return {
        sub: claims.sub,
        email,
        name: optionalString(claims.name),
        picture: googlePicture(claims.picture),
    };
};

export const completeGoogleCode = async (code: string, state: string): Promise<GoogleIdentity> => {
    const idToken = await exchangeCode(code, state);
    return verifyGoogleIdToken(idToken, deriveFromState(state, 'nonce'));
};
