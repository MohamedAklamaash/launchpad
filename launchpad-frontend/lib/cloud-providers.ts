import type { AwsRegion, PlatformCapabilities } from '@/lib/api/infrastructures';
import type { CloudProvider, ComputeKind, ComputeType } from '@/types/infrastructure';

export type ProviderStatus = 'ga' | 'preview';

export interface ProviderCompute {
  id: ComputeType;
  label: string;
  kind: ComputeKind;
  enabled: boolean;
}

export interface ProviderDatabase {
  engine: string;
  label: string;
}

export interface ProviderCapability {
  id: CloudProvider;
  label: string;
  status: ProviderStatus;
  available: boolean;
  regions: AwsRegion[];
  compute: ProviderCompute[];
  databases: ProviderDatabase[];
  onboarding: { script: string; shell: string };
}

type ProviderMeta = {
  label: string;
  accountNoun: string;
  idLabel: string;
  idHint: string;
  idPlaceholder: string;
  idError: string;
  idPattern: RegExp;
  cloudShell: string;
  credentialsHint: string;
  script: string;
};

export const PROVIDER_META: Record<CloudProvider, ProviderMeta> = {
  aws: {
    label: 'AWS',
    accountNoun: 'AWS account',
    idLabel: 'AWS account ID',
    idHint: '12 digits',
    idPlaceholder: '123456789012',
    idError: 'Enter the 12-digit account ID, numbers only.',
    idPattern: /^\d{12}$/,
    cloudShell: 'AWS CloudShell',
    credentialsHint: 'a shell with AWS credentials for account',
    script: 'create_aws_role.sh',
  },
  gcp: {
    label: 'Google Cloud',
    accountNoun: 'GCP project',
    idLabel: 'Project ID',
    idHint: '6 to 30 characters',
    idPlaceholder: 'my-project-123',
    idError: 'Use the project ID: 6 to 30 lowercase letters, digits or hyphens, starting with a letter.',
    idPattern: /^[a-z][a-z0-9-]{4,28}[a-z0-9]$/,
    cloudShell: 'Google Cloud Shell',
    credentialsHint: 'Google Cloud Shell, signed in to project',
    script: 'create_gcp_service_account.sh',
  },
  azure: {
    label: 'Azure',
    accountNoun: 'Azure subscription',
    idLabel: 'Subscription ID',
    idHint: 'a GUID',
    idPlaceholder: '00000000-0000-0000-0000-000000000000',
    idError: 'Enter the subscription ID, a GUID like 00000000-0000-0000-0000-000000000000.',
    idPattern: /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i,
    cloudShell: 'Azure Cloud Shell',
    credentialsHint: 'Azure Cloud Shell, signed in to subscription',
    script: 'create_azure_service_principal.sh',
  },
};

export const COMPUTE_META: Record<ComputeType, { label: string; kind: ComputeKind; blurb: string; provisionMinutes?: string }> = {
  ecs_fargate: { label: 'ECS Fargate', kind: 'containers', blurb: 'Serverless containers on ECS', provisionMinutes: '5 to 10' },
  eks: { label: 'EKS', kind: 'kubernetes', blurb: 'EKS Auto Mode cluster', provisionMinutes: '15 to 20' },
  cloud_run: { label: 'Cloud Run', kind: 'containers', blurb: 'Serverless containers on Cloud Run' },
  gke_autopilot: { label: 'GKE Autopilot', kind: 'kubernetes', blurb: 'GKE Autopilot cluster' },
  container_apps: { label: 'Container Apps', kind: 'containers', blurb: 'Serverless containers on Azure Container Apps' },
  aks: { label: 'AKS', kind: 'kubernetes', blurb: 'AKS cluster' },
};

const AWS_DATABASES: ProviderDatabase[] = [
  { engine: 'postgres', label: 'PostgreSQL' },
  { engine: 'mysql', label: 'MySQL' },
  { engine: 'redis', label: 'Redis' },
  { engine: 'docdb', label: 'MongoDB (DocumentDB)' },
];

const PROVIDERS: CloudProvider[] = ['aws', 'gcp', 'azure'];

export function isCloudProvider(value: unknown): value is CloudProvider {
  return typeof value === 'string' && (PROVIDERS as string[]).includes(value);
}

export function providerOf(infra: { cloud_provider?: string | null }): CloudProvider {
  const p = (infra.cloud_provider ?? '').toLowerCase();
  return isCloudProvider(p) ? p : 'aws';
}

export function regionOf(infra: { region?: string | null; metadata?: { aws_region?: string } | null }): string | undefined {
  return infra.region || infra.metadata?.aws_region || undefined;
}

export function computeLabel(computeType: string): string {
  return COMPUTE_META[computeType as ComputeType]?.label ?? computeType;
}

export const COMPUTE_KIND_LABEL: Record<ComputeKind, string> = {
  containers: 'Serverless containers',
  kubernetes: 'Kubernetes',
};

export function computeKindLabel(computeType: string): string | undefined {
  const kind = COMPUTE_META[computeType as ComputeType]?.kind;
  return kind ? COMPUTE_KIND_LABEL[kind] : undefined;
}

export function accountNounOf(infra: { cloud_provider?: string | null }): string {
  return PROVIDER_META[providerOf(infra)].accountNoun;
}

export function providerStatusOf(
  infra: { cloud_provider?: string | null; provider_status?: ProviderStatus },
  providers: ProviderCapability[],
): ProviderStatus {
  return infra.provider_status ?? providers.find((p) => p.id === providerOf(infra))?.status ?? 'ga';
}

type RawRegion = string | { value?: string; id?: string; label?: string };
type RawProvider = {
  id?: string;
  label?: string;
  status?: string;
  available?: boolean;
  regions?: RawRegion[];
  compute?: { id?: string; label?: string; kind?: string; enabled?: boolean }[];
  databases?: { engine?: string; label?: string }[];
  onboarding?: { script?: string; shell?: string };
};

function normalizeRegion(r: RawRegion): AwsRegion | null {
  if (typeof r === 'string') return { value: r, label: r };
  const value = r.value ?? r.id;
  return value ? { value, label: r.label ?? value } : null;
}

function normalizeProvider(raw: RawProvider): ProviderCapability | null {
  if (!isCloudProvider(raw.id)) return null;
  const id = raw.id;
  const compute = (raw.compute ?? [])
    .filter((c) => typeof c.id === 'string' && c.id in COMPUTE_META)
    .map((c) => {
      const cid = c.id as ComputeType;
      const kind: ComputeKind = c.kind === 'kubernetes' || c.kind === 'containers' ? c.kind : COMPUTE_META[cid].kind;
      return { id: cid, label: c.label || COMPUTE_META[cid].label, kind, enabled: c.enabled !== false };
    });
  return {
    id,
    label: raw.label || PROVIDER_META[id].label,
    status: raw.status === 'preview' ? 'preview' : 'ga',
    available: raw.available !== false,
    regions: (raw.regions ?? []).map(normalizeRegion).filter((r): r is AwsRegion => r !== null),
    compute,
    databases: (raw.databases ?? [])
      .filter((d): d is { engine: string; label?: string } => typeof d.engine === 'string')
      .map((d) => ({ engine: d.engine, label: d.label || d.engine })),
    onboarding: {
      script: raw.onboarding?.script || PROVIDER_META[id].script,
      shell: raw.onboarding?.shell || 'bash',
    },
  };
}

export function normalizeCapabilities(raw: PlatformCapabilities | null | undefined): ProviderCapability[] {
  if (raw && Array.isArray(raw.providers)) {
    return raw.providers
      .map((p) => normalizeProvider(p as RawProvider))
      .filter((p): p is ProviderCapability => p !== null);
  }
  const legacy = raw?.compute_types ?? [{ value: 'ecs_fargate' as const, label: 'ECS Fargate', enabled: true }];
  return [
    {
      id: 'aws',
      label: 'AWS',
      status: 'ga',
      available: true,
      regions: [],
      compute: legacy.map((c) => ({
        id: c.value,
        label: COMPUTE_META[c.value].label,
        kind: COMPUTE_META[c.value].kind,
        enabled: c.enabled,
      })),
      databases: AWS_DATABASES,
      onboarding: { script: PROVIDER_META.aws.script, shell: 'bash' },
    },
  ];
}
