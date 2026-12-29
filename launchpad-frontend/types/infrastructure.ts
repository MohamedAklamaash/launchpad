import type { RunningInfrastructure } from '@/lib/cost';
import type { FailureHint } from './failure-hint';

export type InfrastructureStatus = 'PENDING' | 'PROVISIONING' | 'ACTIVE' | 'UPDATING' | 'ERROR' | 'DESTROYING' | 'DESTROYED';

export type CloudProvider = 'aws' | 'gcp' | 'azure' | 'byo';

export type AwsComputeType = 'ecs_fargate' | 'eks';

export type ComputeType =
  | AwsComputeType | 'ec2' | 'gke_autopilot' | 'cloud_run' | 'gce' | 'aks' | 'container_apps' | 'azure_vm' | 'byo_k8s';

export type ComputeKind = 'containers' | 'kubernetes' | 'vm';

export type ProviderIdentity = {
  account_id?: string;
  project_id?: string;
  service_account_email?: string;
  tenant_id?: string;
  subscription_id?: string;
  client_id?: string;
  project_number?: string;
  resource_group?: string;
  trust_mode?: 'client_secret' | 'consent';
  server?: string;
  namespace?: string;
  service_account?: string;
  ingress_class?: string;
  ingress_namespace?: string;
  connect_mode?: 'direct' | 'agent';
  registry_insecure?: boolean;
  exposure?: 'ingress' | 'nodeport' | 'loadbalancer';
  base_domain?: string;
  node_address?: string;
  cluster_uid?: string;
  registry?: string;
  discovery_scope?: 'namespace' | 'cluster';
};

export interface InvitedUserSummary {
  id: string;
  email: string;
  user_name: string;
  role: string;
}

export interface Infrastructure {
  id: string;
  name: string;
  cloud_provider: string;
  region?: string | null;
  provider_identity?: ProviderIdentity | null;
  /** Admin-consent progress, for providers whose trust starts with a consent redirect. */
  provider_consent?: ProviderConsentStatus | null;
  provider_status?: 'ga' | 'beta' | 'preview';
  max_cpu: number;
  max_memory: number;
  code: string;
  compute_type: ComputeType;
  owner_id: string;
  user_id: string;
  status: InfrastructureStatus;
  is_cloud_authenticated: boolean;
  is_mock?: boolean;
  policy_version?: number | null;
  current_policy_version?: number | null;
  required_policy_version?: number | null;
  policy_refresh_required?: boolean;
  invited_users?: InvitedUserSummary[];
  onboarding_method?: 'script' | 'cloudformation';
  cfn_stack_name?: string | null;
  platform_account_id: string | null;
  platform_user: string | null;
  /** AWS only: how Launchpad assumes the role, and which mode new commands should use. Null for other providers. */
  provider_trust?: ProviderTrust | null;
  metadata?: { aws_region?: string; [key: string]: string | undefined };
  exited_at?: string | null;
  /** Trial mode: when Launchpad deletes everything on its own. Null or absent when off. */
  expires_at?: string | null;
  created_at: string;
  updated_at: string;
  environment?: Environment;
}

export interface Environment {
  id: string;
  infrastructure_id: string;
  vpc_id?: string;
  ecs_cluster_arn?: string;
  alb_arn?: string;
  alb_dns?: string;
  ecr_repository_url?: string;
  task_execution_role_arn?: string;
  subnet_ids?: string[];
  security_group_ids?: string[];
  status: InfrastructureStatus;
}

export interface InfrastructureCreate {
  name: string;
  cloud_provider: CloudProvider;
  region?: string;
  max_cpu: number;
  max_memory: number;
  code: string;
  compute_type: ComputeType;
  metadata?: { aws_region?: string;[key: string]: string | undefined };
  /** Delete everything this many hours after creation. 0 is explicitly off; omitted means the organization's default, if any. */
  ttl_hours?: number;
}

export type AwsTrustMode = 'external_id' | 'web_identity';
/** How Launchpad reaches the account: AWS ExternalId or keyless; Azure client secret, keyless or consent. */
export type TrustMode = AwsTrustMode | 'client_secret' | 'consent';

export interface ProviderTrust {
  mode: TrustMode;
  default_mode: TrustMode;
  issuer?: string;
  audience?: string;
  subject?: string;
}

export interface ProviderConsentStatus {
  trust_mode?: string | null;
  granted: boolean;
  tenant_id?: string | null;
}

/** One-time consent link returned with the onboarding token (Azure: Launchpad's multi-tenant app). */
export interface ProviderConsentLink {
  url: string;
  client_id: string;
}

export interface InfrastructureCreateResponse extends Infrastructure {
  onboarding_token: string;
  consent?: ProviderConsentLink | null;
}

export interface ProvisioningLogs {
  status: InfrastructureStatus;
  error_message: string | null;
  failure_hint?: FailureHint | null;
  logs: string;
  withheld_lines: number;
  truncated: boolean;
  updated_at: string;
}

export type CostSource = 'actual' | 'estimate' | 'mock';

export interface AppCost {
  app: string;
  amount_usd: number;
  source: CostSource;
}

export interface SharedCost {
  amount_usd: number;
  source: CostSource;
  note?: string;
}

export interface TagActivation {
  activated: boolean | null;
  reason: string | null;
}

export interface InfrastructureCosts {
  infrastructure_id: string;
  compute_type: ComputeType;
  window_start: string;
  window_end: string;
  currency: string;
  apps: AppCost[];
  shared: SharedCost;
  tag_activation: TagActivation;
  is_mock: boolean;
  cached: boolean;
}

export type NukeRunStatus = 'PENDING' | 'RUNNING' | 'FAILED' | 'COMPLETED';

export type NukeStepStatus =
  | 'pending'
  | 'running'
  | 'success'
  | 'failed'
  | 'policy_refresh_required'
  | 'customer_action_required'
  | 'skipped';

export type NukePhase = 'PENDING' | 'DESTROYING' | 'SWEEPING' | 'VERIFYING' | 'ACCESS_REVOKED' | 'DELETED';

export type NukeResourceOwner = 'terraform' | 'sweep' | 'access' | 'data';

export type NukeResourceStatus = 'present' | 'deleted' | 'failed' | 'retained' | 'manual';

export interface NukeStep {
  key: string;
  label: string;
  status: NukeStepStatus;
  detail: unknown;
}

export interface NukeResource {
  kind: string;
  type: string;
  id: string;
  name: string;
  location: string;
  billable: boolean;
  usd_per_day: number | null;
  owner: NukeResourceOwner;
  status: NukeResourceStatus;
  reason: string;
  manual_commands: string[];
  link: string;
}

export interface NukeOptions {
  retain_snapshots?: boolean;
}

export interface NukePlan {
  infrastructure_id: string;
  provider: string;
  options: NukeOptions;
  resources: NukeResource[];
  usd_per_day: number | null;
  shared_with: string[];
  legacy: boolean;
  /** Per-day estimate at list prices (legacy AWS plans only): the recorded rows have no NAT gateway or public IPs. */
  estimate?: { items: { label: string; usd_per_day: number }[]; usd_per_day: number } | null;
}

export interface NukeCertificate {
  infrastructure_id: string;
  infrastructure_name: string;
  provider: string;
  account: string;
  region: string;
  issued_at: string;
  checker: string;
  checked_scopes: string[];
  deleted: number;
  retained: NukeResource[];
  manual: NukeResource[];
  usd_per_day_remaining: number | null;
  nothing_billable_left: boolean;
  access_removed: boolean;
  simulated: boolean;
  /** Present once the customer-run removal script has reported back. */
  customer_verify?: CustomerVerify;
}

export interface CustomerVerify {
  ok: boolean;
  leftovers: NukeResource[];
  usd_per_day_total?: number;
  checked_scopes?: string[];
  unchecked_scopes?: string[];
  checked_at?: string;
  received_at?: string;
}

export interface NukeReportToken {
  command: string;
  report_url: string;
  expires_at: string;
}

export interface NukeStatus {
  infrastructure_id: string;
  status: NukeRunStatus;
  phase: NukePhase;
  provider: string;
  options: NukeOptions;
  steps: NukeStep[];
  leftovers: NukeResource[];
  resources: NukeResource[];
  report: { verify?: unknown; access?: unknown; certificate?: NukeCertificate };
  started_at: string | null;
  finished_at: string | null;
}

export interface CfnVerifyResponse {
  status: 'accepted' | 'already_queued';
  infrastructure_id: string;
  is_cloud_authenticated: true;
  policy_version: number | null;
  cfn_stack_name: string | null;
}

export interface CfnRefreshResponse {
  infrastructure_id: string;
  stack_name: string;
  change_set_id: string;
  target_compute_type: ComputeType;
  review_url: string;
}

export interface IdleHint {
  idle: boolean;
  idle_days: number;
  threshold_days: number;
  last_activity_at: string | null;
}

/** `estimate` is parsed with parseCostEstimate (lib/cost.ts), so it can be absent. */
export interface CostHints {
  infrastructure_id?: string;
  estimate?: unknown;
  idle?: IdleHint;
}

export interface RunningCosts {
  infrastructures: RunningInfrastructure[];
  usd_per_day: number;
  usd_per_month: number;
  as_of?: string;
}

export interface TtlState {
  expires_at: string | null;
}
