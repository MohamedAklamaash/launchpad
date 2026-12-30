import type { AppHealthState } from '@/lib/app-health';
import type { BuildStrategy } from '@/lib/build-strategy';
import type { FailureHint } from './failure-hint';

export type ApplicationStatus = 'CREATED' | 'BUILDING' | 'PUSHING_IMAGE' | 'DEPLOYING' | 'ACTIVE' | 'SLEEPING' | 'FAILED';

export type AppKind = 'web' | 'worker' | 'cron';
export type ConcurrencyPolicy = 'forbid' | 'replace';

export interface CronJob {
  schedule: string;
  timezone: string;
  concurrency_policy: ConcurrencyPolicy;
  timeout_seconds: number;
  retries: number;
  description: string | null;
  next_runs: string[];
  enforces: { timeout: boolean; retries: boolean };
}

export type JobRunStatus = 'succeeded' | 'failed' | 'running' | 'unknown';

export interface JobRun {
  started_at: string;
  finished_at: string | null;
  duration_seconds: number | null;
  exit_code: number | null;
  status: JobRunStatus;
}

export interface JobRunsResponse {
  supported: boolean;
  runs: JobRun[];
  note: string | null;
}

export interface CronPreview {
  valid: boolean;
  error: string | null;
  description: string | null;
  next_runs: string[];
}

export interface ApplicationSummary {
  id: string;
  name: string;
  status: ApplicationStatus;
  is_sleeping?: boolean;
  health_state?: AppHealthState;
  health_reason?: string;
  cpu: number;
  memory: number;
  port: number;
}

export interface Application {
  id: string;
  name: string;
  description: string | null;
  infrastructure_id: string;
  kind?: AppKind;
  start_command?: string | null;
  install_command?: string | null;
  build_command?: string | null;
  job?: CronJob | null;
  status: ApplicationStatus;
  is_sleeping: boolean;
  health_state?: AppHealthState;
  health_reason?: string;
  alerts_enabled?: boolean;
  auto_deploy_paused: boolean;
  webhook_configured: boolean;
  source_provider?: string;
  last_webhook_at: string | null;
  last_webhook_result: string | null;
  cpu: number;
  memory: number;
  machine_size: string;
  storage: number;
  port: number;
  url: string;
  branch: string;
  dockerfile_path: string;
  build_strategy: BuildStrategy;
  build_context: string | null;
  envs: Record<string, string>;
  attached_database_ids: string[];
  preview_deployments: boolean;
  preview_max_concurrent: number;
  preview: PrPreview | null;
  deployment_url: string | null;
  host_url: string | null;
  host_url_status: string | null;
  infrastructure_exited: boolean;
  build_id: string | null;
  error_message: string | null;
  failure_hint?: FailureHint | null;
  webhook_hint?: FailureHint | null;
  created_at: string;
  updated_at: string;
}

export interface PrPreview {
  application_id: string;
  parent_id: string;
  pr_number: number;
  pr_title: string;
  pr_url: string;
  status: ApplicationStatus;
  url: string | null;
  error_message: string | null;
  expires_at: string;
  dropped_env_keys: string[];
  created_at: string;
  updated_at: string;
}

export type DeploymentTriggeredBy = 'DEPLOY' | 'ROLLBACK';

export interface Deployment {
  id: string;
  image_tag: string;
  commit_sha: string | null;
  compute_type: string;
  status: 'SUCCEEDED' | 'FAILED';
  triggered_by: DeploymentTriggeredBy;
  created_at: string;
  rollback_addressable: boolean;
  has_build_logs: boolean;
}

export interface RollbackPreview {
  deployment_id: string;
  image_tag: string;
  commit_sha: string | null;
  compute_type: string;
  cpu: number;
  memory: number;
  port: number;
  deployed_at: string;
  added_keys: string[];
  removed_keys: string[];
  values_changed: boolean;
}

export interface ApplicationCreate {
  infrastructure_id: string;
  name: string;
  description?: string;
  project_remote_url: string;
  project_branch: string;
  source_provider?: string;
  dockerfile_path?: string;
  build_strategy?: BuildStrategy;
  build_context?: string;
  port?: number;
  /** Managed compute is sized by Launchpad: omit. VM targets: a machine type id. */
  machine_size?: string;
  alloted_cpu?: number;
  alloted_memory?: number;
  envs?: Record<string, string>;
  attached_database_ids?: string[];
  kind?: AppKind;
  start_command?: string;
  install_command?: string;
  build_command?: string;
  schedule?: string;
  timezone?: string;
  concurrency_policy?: ConcurrencyPolicy;
  timeout_seconds?: number;
  retries?: number;
}

export type RuntimeLogContainer = 'app' | 'proxy';

export interface RuntimeLogEvent {
  timestamp: string;
  message: string;
}

export interface RuntimeLogsResponse {
  events: RuntimeLogEvent[];
  next_cursor: string | null;
  truncated: boolean;
}

export interface RuntimeLogsQuery {
  container?: RuntimeLogContainer;
  minutes?: number;
  cursor?: string;
  previous?: boolean;
}

export type BuildLogContainer = 'init' | 'kaniko';

export interface BuildLogEvent {
  timestamp: string;
  message: string;
  container: BuildLogContainer;
}

export interface BuildLogsResponse {
  events: BuildLogEvent[];
  next_cursor: string | null;
  complete: boolean;
}

export interface BuildLogsQuery {
  cursor?: string;
  limit?: number;
}

export type AppMetricsRange = '1h' | '6h' | '24h' | '7d';

export interface MetricPoint {
  t: string;
  v: number;
}

export type MetricSeriesName =
  | 'cpu_percent'
  | 'memory_percent'
  | 'request_count'
  | 'latency_p50_ms'
  | 'latency_p95_ms'
  | 'http_4xx'
  | 'http_5xx'
  | 'healthy_targets'
  | 'network_in_bytes'
  | 'network_out_bytes';

export interface AppMetricsResponse {
  range: AppMetricsRange;
  period_seconds: number;
  compute_type: string;
  generated_at: string;
  cached: boolean;
  series: Record<MetricSeriesName, MetricPoint[]>;
  unavailable?: Partial<Record<MetricSeriesName, string>>;
}

export interface ApplicationUpdate {
  name?: string;
  description?: string;
  alerts_enabled?: boolean;
  project_branch?: string;
  dockerfile_path?: string;
  build_strategy?: BuildStrategy;
  /** Empty clears the command. */
  install_command?: string;
  build_command?: string;
  start_command?: string;
  port?: number;
  machine_size?: string;
  envs?: Record<string, string>;
  attached_database_ids?: string[];
  preview_deployments?: boolean;
  preview_max_concurrent?: number;
}
