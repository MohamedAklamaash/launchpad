import { createServer, type IncomingMessage, type Server, type ServerResponse } from 'node:http';
import type { AddressInfo } from 'node:net';

export const TOKEN = 'lpt_' + 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0U1v'.slice(0, 43);

export const INFRA_1 = '11111111-1111-4111-8111-111111111111';
export const INFRA_2 = '22222222-2222-4222-8222-222222222222';
export const APP_WEB_1 = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1';
export const APP_API = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2';
export const APP_WEB_2 = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa3';
export const APP_WORKER = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa4';
export const DEP_CURRENT = 'dddddddd-dddd-4ddd-8ddd-dddddddddd01';
export const DEP_PREVIOUS = 'dddddddd-dddd-4ddd-8ddd-dddddddddd02';
export const DEP_OLD = 'dddddddd-dddd-4ddd-8ddd-dddddddddd03';

export interface Recorded {
    method: string;
    path: string;
    query: Record<string, string>;
    authorization: string | undefined;
}

export interface Forced {
    status: number;
    body?: unknown;
    headers?: Record<string, string>;
}

export interface FakeState {
    scope: 'read' | 'deploy';
    tokenProblem?: 'token_invalid' | 'token_expired' | 'token_revoked';
    logs: { timestamp: string; message: string }[];
    force: (req: Recorded) => Forced | undefined;
    failConnectionsLeft: number;
    failPostConnections: boolean;
}

export interface FakeApi {
    url: string;
    requests: Recorded[];
    state: FakeState;
    mutations(): Recorded[];
    close(): Promise<void>;
}

const apps = [
    { id: APP_WEB_1, name: 'web', status: 'ACTIVE', infra: INFRA_1 },
    { id: APP_API, name: 'api', status: 'FAILED', infra: INFRA_1 },
    { id: APP_WEB_2, name: 'web', status: 'ACTIVE', infra: INFRA_2 },
    { id: APP_WORKER, name: 'worker', status: 'SLEEPING', infra: INFRA_2 },
];

function appSummary(a: (typeof apps)[number]) {
    return {
        id: a.id,
        name: a.name,
        cpu: 0.25,
        memory: 0.5,
        port: 8080,
        status: a.status,
        is_sleeping: a.status === 'SLEEPING',
        health_state: a.status === 'ACTIVE' ? 'healthy' : 'not_deployed',
        health_reason: 'ok',
        alerts_enabled: true,
        updated_at: '2026-12-29T10:00:00Z',
    };
}

function appDetail(a: (typeof apps)[number]) {
    return {
        ...appSummary(a),
        infrastructure_id: a.infra,
        host_url: a.status === 'ACTIVE' ? `https://${a.name}.example.test` : null,
        host_url_status: null,
        error_message: a.status === 'FAILED' ? 'build failed: exit 1' : null,
        failure_hint:
            a.status === 'FAILED'
                ? {
                      code: 'build',
                      reason: 'The build step failed',
                      next_step: 'Check the Dockerfile',
                      steps: ['Check the Dockerfile path in Settings.', 'Click Retry.'],
                  }
                : null,
        install_command: a.id === APP_API ? 'npm ci' : '',
        build_command: a.id === APP_API ? 'npm run build' : '',
        start_command: a.id === APP_API ? 'node server.js' : '',
        envs: { DATABASE_URL: 'masked-value-should-never-print' },
    };
}

const deployments = [
    { id: DEP_CURRENT, commit_sha: 'c0ffee1234567', created_at: '2026-12-29T09:00:00Z' },
    { id: DEP_PREVIOUS, commit_sha: 'beef0000000000', created_at: '2026-12-28T09:00:00Z' },
    { id: DEP_OLD, commit_sha: 'abc1230000000', created_at: '2026-12-27T09:00:00Z' },
].map((d) => ({
    ...d,
    image_tag: `img-${d.id.slice(-2)}`,
    compute_type: 'ecs_fargate',
    status: 'SUCCEEDED',
    triggered_by: 'DEPLOY',
    rollback_addressable: true,
    has_build_logs: false,
}));

function send(
    res: ServerResponse,
    status: number,
    body: unknown,
    headers: Record<string, string> = {},
) {
    const text = body === undefined ? '' : JSON.stringify(body);
    res.writeHead(status, { 'content-type': 'application/json', ...headers });
    res.end(text);
}

function authFailure(state: FakeState, req: Recorded, method: string): Forced | undefined {
    if (state.tokenProblem) {
        return {
            status: 401,
            body: { message: `token problem: ${state.tokenProblem}`, code: state.tokenProblem },
        };
    }
    if (req.authorization !== `Bearer ${TOKEN}`) {
        return { status: 401, body: { message: 'Invalid token', code: 'token_invalid' } };
    }
    if (method === 'POST' && state.scope === 'read') {
        return { status: 403, body: { message: 'Scope too low', code: 'scope_insufficient' } };
    }
    return undefined;
}

function route(state: FakeState, req: Recorded): Forced {
    const p = req.path;
    const m = req.method;
    if (m === 'GET' && p === '/api/api-tokens/self') {
        return {
            status: 200,
            body: {
                token: {
                    id: 't1',
                    name: 'laptop',
                    scope: state.scope,
                    expires_at: '2027-03-29T00:00:00Z',
                    last_used_at: null,
                },
                user: { id: 'u1', email: 'dev@example.test', user_name: 'dev' },
                organization: { id: 'o1', name: 'Acme', role: 'admin' },
            },
        };
    }
    if (m === 'GET' && p === '/api/infrastructures/') {
        return {
            status: 200,
            body: [
                {
                    id: INFRA_1,
                    name: 'prod',
                    cloud_provider: 'aws',
                    compute_type: 'ecs_fargate',
                    status: 'ACTIVE',
                    region: 'us-east-2',
                },
                {
                    id: INFRA_2,
                    name: 'staging',
                    cloud_provider: 'gcp',
                    compute_type: 'cloud_run',
                    status: 'ACTIVE',
                    region: 'us-central1',
                },
            ],
        };
    }
    if (m === 'GET' && p === '/api/applications/') {
        const infra = req.query.infrastructure_id;
        return { status: 200, body: apps.filter((a) => a.infra === infra).map(appSummary) };
    }
    const match = /^\/api\/applications\/([0-9a-f-]{36})(\/.*)?$/.exec(p);
    const app = apps.find((a) => a.id === match?.[1]);
    if (!match || !app) return { status: 404, body: { error: 'Application not found' } };
    const rest = match[2] ?? '';
    if (m === 'GET' && rest === '') return { status: 200, body: appDetail(app) };
    if (m === 'GET' && rest === '/deployments') return { status: 200, body: deployments };
    if (m === 'GET' && rest === '/fix-proposals') {
        return {
            status: 200,
            body: {
                supported: true,
                provider_label: 'GitHub',
                repository: 'acme/shop',
                branch: 'main',
                access: { can_write: true, identity: 'alice', reason: '' },
                proposals: [
                    {
                        id: 'node-start-script',
                        title: 'Add a start script to package.json',
                        explanation: 'package.json has no start script.',
                        addresses: ['buildpacks_no_start_entry'],
                        resolves_refusal: false,
                        files: [
                            {
                                path: 'package.json',
                                status: 'modified',
                                mode: '100644',
                                lines: [{ type: 'add', text: 'SECRET-LINE-FROM-REPO' }],
                            },
                        ],
                    },
                ],
            },
        };
    }
    if (m === 'GET' && rest === '/metrics') {
        return {
            status: 200,
            body: { range: req.query.range ?? '1h', series: { cpu: [1, 2] }, unavailable: {} },
        };
    }
    if (m === 'GET' && rest === '/logs') {
        const from = req.query.cursor ? Number(req.query.cursor) : 0;
        return {
            status: 200,
            body: {
                events: state.logs.slice(from),
                next_cursor: String(state.logs.length),
                truncated: false,
            },
        };
    }
    const postOk = (extra: object = {}) => ({
        status: 202,
        body: { message: 'queued', application_id: app.id, status: 'QUEUED', ...extra },
    });
    if (m === 'POST' && ['/deploy', '/retry', '/sleep', '/wake'].includes(rest)) return postOk();
    if (m === 'POST' && /^\/deployments\/[0-9a-f-]{36}\/rollback$/.test(rest)) {
        return postOk({ deployment_id: rest.split('/')[2] });
    }
    return { status: 404, body: { error: 'Not found' } };
}

export async function startFakeApi(): Promise<FakeApi> {
    const requests: Recorded[] = [];
    const state: FakeState = {
        scope: 'deploy',
        logs: [
            { timestamp: '2026-12-29T10:00:00Z', message: 'server started' },
            { timestamp: '2026-12-29T10:00:01Z', message: 'listening on 8080' },
        ],
        force: () => undefined,
        failConnectionsLeft: 0,
        failPostConnections: false,
    };
    const server: Server = createServer((incoming: IncomingMessage, res: ServerResponse) => {
        if (state.failPostConnections && incoming.method === 'POST') {
            incoming.socket.destroy();
            return;
        }
        if (state.failConnectionsLeft > 0) {
            state.failConnectionsLeft -= 1;
            incoming.socket.destroy();
            return;
        }
        const url = new URL(incoming.url ?? '/', 'http://fake');
        const rec: Recorded = {
            method: incoming.method ?? 'GET',
            path: url.pathname,
            query: Object.fromEntries(url.searchParams),
            authorization: incoming.headers.authorization,
        };
        requests.push(rec);
        const out = state.force(rec) ?? authFailure(state, rec, rec.method) ?? route(state, rec);
        send(res, out.status, out.body, out.headers);
    });
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
    const { port } = server.address() as AddressInfo;
    return {
        url: `http://127.0.0.1:${port}`,
        requests,
        state,
        mutations: () => requests.filter((r) => r.method !== 'GET'),
        close: () =>
            new Promise<void>((resolve) => {
                server.closeAllConnections();
                server.close(() => resolve());
            }),
    };
}
