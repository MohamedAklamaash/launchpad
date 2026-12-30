export interface SelfResponse {
    token: {
        id: string;
        name: string;
        scope: 'read' | 'deploy';
        expires_at: string | null;
        last_used_at: string | null;
    };
    user: { id: string; email: string; user_name: string };
    organization: { id: string; name: string; role: string } | null;
}

export interface Infrastructure {
    id: string;
    name: string;
    cloud_provider?: string;
    compute_type?: string;
    status?: string;
    region?: string;
    [key: string]: unknown;
}

export interface AppSummary {
    id: string;
    name: string;
    status: string;
    is_sleeping?: boolean;
    health_state?: string;
    health_reason?: string;
    cpu?: number;
    memory?: number;
    port?: number;
    updated_at?: string;
    [key: string]: unknown;
}

export interface AppListEntry extends AppSummary {
    infrastructure_id: string;
    infrastructure_name: string;
}

export interface FixProposalSummary {
    id: string;
    title: string;
    explanation: string;
    addresses: string[];
    resolves_refusal: boolean;
    files: { path: string; status: string; mode: string }[];
}

export interface FixProposalList {
    supported: boolean;
    provider_label: string;
    repository?: string;
    branch?: string;
    proposals: FixProposalSummary[];
    access: { can_write: boolean; identity: string; reason: string } | null;
}

export interface AppDetail extends AppSummary {
    infrastructure_id?: string;
    host_url?: string | null;
    host_url_status?: string | null;
    error_message?: string | null;
    install_command?: string | null;
    build_command?: string | null;
    start_command?: string | null;
    failure_hint?: {
        code: string;
        reason: string;
        next_step: string;
        steps?: string[];
        snippet?: { title: string; language: string; code: string } | null;
        deployment_id?: string | null;
        action?: { label: string; field: string } | null;
    } | null;
    envs?: unknown;
}

export interface Deployment {
    id: string;
    image_tag: string;
    commit_sha: string | null;
    status: string;
    triggered_by: string;
    created_at: string;
    rollback_addressable: boolean;
    [key: string]: unknown;
}

export interface LogEvent {
    timestamp: string;
    message: string;
}

export interface LogsPage {
    events: LogEvent[];
    next_cursor: string | null;
    truncated: boolean;
}

export interface ActionResult {
    message?: string;
    application_id?: string;
    deployment_id?: string;
    status?: string;
    [key: string]: unknown;
}

export interface LogsParams {
    minutes?: number;
    cursor?: string;
    container?: string;
    previous?: boolean;
}
