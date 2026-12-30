import { createServer, type IncomingMessage, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { createHash, randomBytes } from 'node:crypto';

export const FAKE_GITLAB_CLIENT_ID = 'fake-gitlab-client';
export const FAKE_GITLAB_CLIENT_SECRET = 'fake-gitlab-secret';
export const FAKE_BITBUCKET_CLIENT_ID = 'fake-bitbucket-client';
export const FAKE_BITBUCKET_CLIENT_SECRET = 'fake-bitbucket-secret';

export interface FakeSourceProfile {
    id: string;
    username: string;
    name?: string;
    email: string;
    confirmed?: boolean;
}

interface Grant {
    profile: FakeSourceProfile;
    challenge: string | null;
}

export interface TokenRequest {
    provider: 'gitlab' | 'bitbucket';
    grantType: string;
    codeVerifierSeen: string | null;
    basicAuth: string | null;
    redirectUri: string | null;
}

const readBody = async (req: IncomingMessage): Promise<string> => {
    const chunks: Buffer[] = [];
    for await (const chunk of req) chunks.push(chunk as Buffer);
    return Buffer.concat(chunks).toString('utf8');
};

const sha256 = (value: string): string => createHash('sha256').update(value).digest('base64url');

export const startFakeSourceIdp = async () => {
    const codes = new Map<string, Grant>();
    const accessTokens = new Map<string, FakeSourceProfile>();
    const refreshTokens = new Map<string, FakeSourceProfile>();
    const tokenRequests: TokenRequest[] = [];
    const behavior = { rejectRefresh: false, profileOutage: false };
    let base = '';

    const issue = (profile: FakeSourceProfile) => {
        const access = `at-${randomBytes(8).toString('hex')}`;
        const refresh = `rt-${randomBytes(8).toString('hex')}`;
        accessTokens.set(access, profile);
        refreshTokens.set(refresh, profile);
        return { access_token: access, refresh_token: refresh, expires_in: 7200 };
    };

    const profileFor = (req: IncomingMessage): FakeSourceProfile | null => {
        const header = req.headers.authorization ?? '';
        return accessTokens.get(header.replace(/^Bearer /, '')) ?? null;
    };

    const tokenEndpoint = (
        provider: TokenRequest['provider'],
        form: URLSearchParams,
        req: IncomingMessage,
    ) => {
        const grantType = form.get('grant_type') ?? '';
        tokenRequests.push({
            provider,
            grantType,
            codeVerifierSeen: form.get('code_verifier'),
            basicAuth: req.headers.authorization ?? null,
            redirectUri: form.get('redirect_uri'),
        });
        if (grantType === 'authorization_code') {
            const grant = codes.get(form.get('code') ?? '');
            codes.delete(form.get('code') ?? '');
            if (!grant) return { status: 400, body: { error: 'invalid_grant' } };
            const verifier = form.get('code_verifier');
            if (grant.challenge && (!verifier || sha256(verifier) !== grant.challenge)) {
                return { status: 400, body: { error: 'invalid_grant' } };
            }
            return { status: 200, body: issue(grant.profile) };
        }
        const profile = refreshTokens.get(form.get('refresh_token') ?? '');
        refreshTokens.delete(form.get('refresh_token') ?? '');
        if (!profile || behavior.rejectRefresh) {
            return { status: 400, body: { error: 'invalid_grant' } };
        }
        return { status: 200, body: issue(profile) };
    };

    const gitlabUser = (p: FakeSourceProfile) => ({
        id: Number(p.id),
        username: p.username,
        name: p.name ?? p.username,
        email: p.email,
        confirmed_at: p.confirmed === false ? null : '2024-01-01T00:00:00Z',
    });

    const route = async (req: IncomingMessage) => {
        const url = new URL(req.url ?? '/', base || 'http://localhost');
        const form = new URLSearchParams(req.method === 'POST' ? await readBody(req) : '');
        if (url.pathname === '/oauth/token') return tokenEndpoint('gitlab', form, req);
        if (url.pathname === '/site/oauth2/access_token') {
            return tokenEndpoint('bitbucket', form, req);
        }
        const profile = profileFor(req);
        if (!profile || behavior.profileOutage) return { status: 401, body: {} };
        if (url.pathname === '/api/v4/user') return { status: 200, body: gitlabUser(profile) };
        if (url.pathname === '/api/v4/user/emails') {
            return {
                status: 200,
                body: [
                    {
                        email: profile.email,
                        confirmed_at: profile.confirmed === false ? null : '2024-01-01T00:00:00Z',
                    },
                ],
            };
        }
        if (url.pathname === '/2.0/user') {
            return {
                status: 200,
                body: {
                    uuid: `{${profile.id}}`,
                    nickname: profile.username,
                    display_name: profile.name ?? profile.username,
                },
            };
        }
        if (url.pathname === '/2.0/user/emails') {
            return {
                status: 200,
                body: {
                    values: [
                        {
                            email: profile.email,
                            is_primary: true,
                            is_confirmed: profile.confirmed !== false,
                        },
                    ],
                },
            };
        }
        return { status: 404, body: {} };
    };

    const server: Server = createServer((req, res) => {
        route(req)
            .then(({ status, body }) => {
                res.writeHead(status, { 'content-type': 'application/json' });
                res.end(JSON.stringify(body));
            })
            .catch(() => {
                res.writeHead(500);
                res.end();
            });
    });
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
    base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;

    return {
        url: base,
        tokenRequests,
        behavior,
        authorize(location: string, profile: FakeSourceProfile) {
            const target = new URL(location);
            const code = `code-${randomBytes(8).toString('hex')}`;
            codes.set(code, { profile, challenge: target.searchParams.get('code_challenge') });
            return { code, state: target.searchParams.get('state')!, target };
        },
        refreshTokenFor(accessToken: string): string | undefined {
            const profile = accessTokens.get(accessToken);
            return [...refreshTokens.entries()].find(([, p]) => p === profile)?.[0];
        },
        close: () => new Promise<void>((resolve) => server.close(() => resolve())),
    };
};
