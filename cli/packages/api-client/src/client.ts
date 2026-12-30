import { ApiError, NetworkError, UsageError } from './errors';
import { redact } from './redact';
import type {
    ActionResult,
    AppDetail,
    AppSummary,
    Deployment,
    FixProposalList,
    Infrastructure,
    LogsPage,
    LogsParams,
    SelfResponse,
} from './types';

export const DEFAULT_API_URL = 'https://launchpad1.aklamaash.me';

export interface ClientOptions {
    apiUrl: string;
    token: string;
    insecureHttp?: boolean;
    fetchImpl?: typeof fetch;
    userAgent?: string;
    timeoutMs?: number;
    getRetries?: number;
    retryDelayMs?: number;
}

const LOCAL_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]']);

export function normalizeApiUrl(raw: string, insecureHttp = false): string {
    let url: URL;
    try {
        url = new URL(raw);
    } catch {
        throw new UsageError(`Invalid API URL: ${raw}`);
    }
    const local = LOCAL_HOSTS.has(url.hostname);
    if (url.protocol === 'http:' && !local && !insecureHttp) {
        throw new UsageError(
            'Refusing to send the token over plain http. Use https, or pass --insecure-http.',
        );
    }
    if (url.protocol !== 'https:' && url.protocol !== 'http:') {
        throw new UsageError(`Unsupported API URL scheme: ${url.protocol}`);
    }
    return url.origin + url.pathname.replace(/\/+$/, '');
}

function listOf<T>(body: unknown, keys: string[]): T[] {
    if (Array.isArray(body)) return body as T[];
    if (body && typeof body === 'object') {
        for (const key of keys) {
            const value = (body as Record<string, unknown>)[key];
            if (Array.isArray(value)) return value as T[];
        }
    }
    throw new ApiError(502, 'Unexpected response shape from the API');
}

export class LaunchpadClient {
    readonly apiUrl: string;
    private readonly fetchImpl: typeof fetch;
    private readonly token: string;
    private readonly userAgent: string;
    private readonly timeoutMs: number;
    private readonly getRetries: number;
    private readonly retryDelayMs: number;

    constructor(opts: ClientOptions) {
        if (!opts.token) throw new UsageError('No token configured. Run `launchpad login`.');
        this.apiUrl = normalizeApiUrl(opts.apiUrl, opts.insecureHttp);
        this.token = opts.token;
        this.fetchImpl = opts.fetchImpl ?? fetch;
        this.userAgent = opts.userAgent ?? 'launchpad-ts';
        this.timeoutMs = opts.timeoutMs ?? 30_000;
        this.getRetries = opts.getRetries ?? 2;
        this.retryDelayMs = opts.retryDelayMs ?? 300;
    }

    async request<T>(
        method: 'GET' | 'POST',
        path: string,
        query?: Record<string, string | number | boolean | undefined>,
    ): Promise<T> {
        const url = new URL(this.apiUrl + path);
        for (const [key, value] of Object.entries(query ?? {})) {
            if (value !== undefined) url.searchParams.set(key, String(value));
        }
        const attempts = method === 'GET' ? this.getRetries + 1 : 1;
        let lastError: NetworkError | undefined;
        for (let attempt = 0; attempt < attempts; attempt++) {
            if (attempt > 0) await new Promise((r) => setTimeout(r, this.retryDelayMs));
            try {
                return await this.once<T>(method, url);
            } catch (err) {
                if (!(err instanceof NetworkError)) throw err;
                lastError = err;
            }
        }
        throw lastError ?? new NetworkError('request failed');
    }

    private async once<T>(method: string, url: URL): Promise<T> {
        let res: Response;
        try {
            res = await this.fetchImpl(url, {
                method,
                redirect: 'manual',
                signal: AbortSignal.timeout(this.timeoutMs),
                headers: {
                    Authorization: `Bearer ${this.token}`,
                    Accept: 'application/json',
                    'User-Agent': this.userAgent,
                },
            });
        } catch (err) {
            const reason = err instanceof Error ? (err.cause ?? err) : err;
            const text = reason instanceof Error ? reason.message : String(reason);
            throw new NetworkError(redact(text, this.token));
        }
        const text = await res.text().catch(() => '');
        if (res.status >= 300 && res.status < 400) {
            throw new ApiError(res.status, 'Unexpected redirect from the API; check --api-url');
        }
        if (!res.ok) throw this.toApiError(res, text);
        if (res.status === 204 || text === '') return {} as T;
        try {
            return JSON.parse(text) as T;
        } catch {
            throw new ApiError(502, 'The API returned a non-JSON response');
        }
    }

    private toApiError(res: Response, text: string): ApiError {
        let message = `HTTP ${res.status}`;
        let code: string | undefined;
        try {
            const body = JSON.parse(text) as Record<string, unknown>;
            if (typeof body.message === 'string') message = body.message;
            else if (typeof body.error === 'string') message = body.error;
            if (typeof body.code === 'string') code = body.code;
        } catch {
            // non-JSON error body: keep the status line
        }
        const header = res.headers.get('retry-after');
        const retryAfter = header !== null && /^\d+$/.test(header) ? Number(header) : undefined;
        return new ApiError(res.status, redact(message, this.token), code, retryAfter);
    }

    self(): Promise<SelfResponse> {
        return this.request('GET', '/api/api-tokens/self');
    }

    async listInfrastructures(): Promise<Infrastructure[]> {
        const body = await this.request<unknown>('GET', '/api/infrastructures/');
        return listOf<Infrastructure>(body, ['infrastructures', 'results', 'data']);
    }

    async listApplications(infrastructureId: string): Promise<AppSummary[]> {
        const body = await this.request<unknown>('GET', '/api/applications/', {
            infrastructure_id: infrastructureId,
        });
        return listOf<AppSummary>(body, ['applications', 'results', 'data']);
    }

    getApplication(id: string): Promise<AppDetail> {
        return this.request('GET', `/api/applications/${id}`);
    }

    /** The fixes Launchpad could propose as a pull request. Read only: the diff lines are dropped, and a token cannot open the request. */
    async fixProposals(id: string): Promise<FixProposalList> {
        const body = await this.request<FixProposalList>(
            'GET',
            `/api/applications/${id}/fix-proposals`,
        );
        const proposals = (body.proposals ?? []).map((p) => ({
            id: p.id,
            title: p.title,
            explanation: p.explanation,
            addresses: p.addresses ?? [],
            resolves_refusal: p.resolves_refusal === true,
            files: (p.files ?? []).map(({ path, status, mode }) => ({ path, status, mode })),
        }));
        return { ...body, proposals };
    }

    async listDeployments(id: string): Promise<Deployment[]> {
        const body = await this.request<unknown>('GET', `/api/applications/${id}/deployments`);
        return listOf<Deployment>(body, ['deployments', 'results', 'data']);
    }

    logs(id: string, params: LogsParams = {}): Promise<LogsPage> {
        return this.request('GET', `/api/applications/${id}/logs`, { ...params });
    }

    metrics(id: string, range?: string): Promise<Record<string, unknown>> {
        return this.request('GET', `/api/applications/${id}/metrics`, { range });
    }

    deploy(id: string): Promise<ActionResult> {
        return this.request('POST', `/api/applications/${id}/deploy`);
    }

    retry(id: string): Promise<ActionResult> {
        return this.request('POST', `/api/applications/${id}/retry`);
    }

    sleep(id: string): Promise<ActionResult> {
        return this.request('POST', `/api/applications/${id}/sleep`);
    }

    wake(id: string): Promise<ActionResult> {
        return this.request('POST', `/api/applications/${id}/wake`);
    }

    rollback(id: string, deploymentId: string): Promise<ActionResult> {
        return this.request('POST', `/api/applications/${id}/deployments/${deploymentId}/rollback`);
    }
}
