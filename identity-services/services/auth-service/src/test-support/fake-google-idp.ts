import { createServer, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { createHash, generateKeyPairSync, randomBytes, type KeyObject } from 'node:crypto';
import jwt from 'jsonwebtoken';

export const FAKE_GOOGLE_CLIENT_ID = 'fake-google-client';
export const FAKE_GOOGLE_CLIENT_SECRET = 'fake-google-secret';

export interface FakeGoogleIdentity {
    sub: string;
    email: string;
    email_verified?: boolean | string;
    name?: string;
    picture?: string;
}

export interface TokenTampering {
    audience?: string;
    issuer?: string;
    expiresInSeconds?: number;
    nonce?: string | null;
    algorithm?: 'RS256' | 'HS256' | 'none';
    signWithOtherKey?: boolean;
    omitEmail?: boolean;
}

interface PendingCode {
    identity: FakeGoogleIdentity;
    nonce: string;
    challenge: string;
    redirectUri: string;
    tampering: TokenTampering;
}

export interface TokenRequestRecord {
    codeVerifierSeen: string | null;
    redirectUri: string | null;
}

const newKey = () => {
    const { privateKey, publicKey } = generateKeyPairSync('rsa', { modulusLength: 2048 });
    return {
        privateKey,
        jwk: publicKey.export({ format: 'jwk' }),
        kid: randomBytes(6).toString('hex'),
    };
};

export const startFakeGoogleIdp = async () => {
    let signing = newKey();
    const published = [signing];
    const attacker = newKey();
    const codes = new Map<string, PendingCode>();
    const tokenRequests: TokenRequestRecord[] = [];
    let base = '';

    const idToken = (pending: PendingCode): string => {
        const { identity, tampering } = pending;
        const claims: Record<string, unknown> = {
            sub: identity.sub,
            ...(tampering.omitEmail ? {} : { email: identity.email }),
            email_verified: 'email_verified' in identity ? identity.email_verified : true,
            name: identity.name,
            picture: identity.picture,
            nonce: tampering.nonce === undefined ? pending.nonce : (tampering.nonce ?? undefined),
        };
        const key = tampering.signWithOtherKey ? attacker : signing;
        const options: jwt.SignOptions = {
            algorithm: tampering.algorithm === 'none' ? 'none' : (tampering.algorithm ?? 'RS256'),
            keyid: key.kid,
            audience: tampering.audience ?? FAKE_GOOGLE_CLIENT_ID,
            issuer: tampering.issuer ?? base,
            expiresIn: tampering.expiresInSeconds ?? 300,
        };
        if (options.algorithm === 'HS256') {
            return jwt.sign(claims, JSON.stringify(signing.jwk), options);
        }
        const secret: KeyObject | string = options.algorithm === 'none' ? '' : key.privateKey;
        return jwt.sign(claims, secret, options);
    };

    const server: Server = createServer((req, res) => {
        const url = new URL(req.url ?? '/', base);
        const json = (status: number, body: unknown) => {
            res.writeHead(status, { 'content-type': 'application/json' });
            res.end(JSON.stringify(body));
        };
        if (url.pathname === '/.well-known/openid-configuration') {
            return json(200, {
                issuer: base,
                authorization_endpoint: `${base}/authorize`,
                token_endpoint: `${base}/token`,
                jwks_uri: `${base}/jwks`,
            });
        }
        if (url.pathname === '/jwks') {
            return json(200, {
                keys: published.map((k) => ({ ...k.jwk, kid: k.kid, alg: 'RS256', use: 'sig' })),
            });
        }
        if (url.pathname === '/token' && req.method === 'POST') {
            const chunks: Buffer[] = [];
            req.on('data', (c: Buffer) => chunks.push(c));
            req.on('end', () => {
                const form = new URLSearchParams(Buffer.concat(chunks).toString());
                const pending = codes.get(form.get('code') ?? '');
                codes.delete(form.get('code') ?? '');
                tokenRequests.push({
                    codeVerifierSeen: form.get('code_verifier'),
                    redirectUri: form.get('redirect_uri'),
                });
                const verifier = form.get('code_verifier') ?? '';
                const challenge = createHash('sha256').update(verifier).digest('base64url');
                const valid =
                    pending &&
                    form.get('client_id') === FAKE_GOOGLE_CLIENT_ID &&
                    form.get('client_secret') === FAKE_GOOGLE_CLIENT_SECRET &&
                    form.get('redirect_uri') === pending.redirectUri &&
                    challenge === pending.challenge;
                if (!valid) return json(400, { error: 'invalid_grant' });
                return json(200, { id_token: idToken(pending), access_token: 'unused' });
            });
            return;
        }
        return json(404, { error: 'not_found' });
    });
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
    base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;

    return {
        base,
        discoveryUrl: `${base}/.well-known/openid-configuration`,
        tokenRequests,
        authorize(
            authorizationUrl: string,
            identity: FakeGoogleIdentity,
            tampering: TokenTampering = {},
        ): { code: string; state: string } {
            const params = new URL(authorizationUrl).searchParams;
            const code = randomBytes(16).toString('hex');
            codes.set(code, {
                identity,
                nonce: params.get('nonce') ?? '',
                challenge: params.get('code_challenge') ?? '',
                redirectUri: params.get('redirect_uri') ?? '',
                tampering,
            });
            return { code, state: params.get('state') ?? '' };
        },
        rotateKey() {
            signing = newKey();
            published.length = 0;
            published.push(signing);
        },
        close: () => new Promise<void>((resolve) => server.close(() => resolve())),
    };
};

export type FakeGoogleIdp = Awaited<ReturnType<typeof startFakeGoogleIdp>>;
