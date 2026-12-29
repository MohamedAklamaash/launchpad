import type { AwsRegion, PlatformCapabilities } from '@/lib/api/infrastructures';
import { adapterFor, COMPUTE_REGISTRY, DEFAULT_PROVIDER, isCloudProvider } from '@/lib/providers';
import type { CloudProvider, ComputeKind, ComputeType } from '@/types/infrastructure';

export { adapterFor, isCloudProvider };

import type { MachineSizeSpec } from '@/lib/providers/types';
import { isProviderStatus, type ProviderStatus } from '@/lib/providers/status';

export type { ProviderStatus };

export interface ProviderCompute {
  id: ComputeType;
  label: string;
  kind: ComputeKind;
  status: ProviderStatus;
  enabled: boolean;
  /** Whether this deployment lets managed databases be created here; absent when the provider registry decides. */
  databases?: boolean;
  /** The raw `baseline_cost` (list prices per day); the wizard parses it with parseCostEstimate so other pages do not load lib/cost. Absent on deployments that do not send it. */
  baselineCost?: unknown;
  /** App kinds this compute runs right now (web, worker, cron); web only when the platform sends none. */
  appKinds: string[];
}

export const COMPUTE_KINDS: Record<ComputeKind, { label: string; noun: string; order: number }> = {
  containers: { label: 'Containers', noun: 'Serverless containers', order: 0 },
  kubernetes: { label: 'Kubernetes', noun: 'Kubernetes cluster', order: 1 },
  vm: { label: 'Docker host (VM)', noun: 'One VM running Docker', order: 2 },
};

function isComputeKind(value: unknown): value is ComputeKind {
  return typeof value === 'string' && value in COMPUTE_KINDS;
}

export interface ProviderDatabase {
  engine: string;
  label: string;
  versions?: string[];
  instanceClasses?: string[];
}

export interface ProviderCapability {
  id: CloudProvider;
  label: string;
  status: ProviderStatus;
  available: boolean;
  regions: AwsRegion[];
  compute: ProviderCompute[];
  databases: ProviderDatabase[];
  defaultCompute?: ComputeType;
  onboarding: { script: string; shell: string };
  /** The provider can list what already exists in a connected account (the "Your cloud" page). */
  discovery: boolean;
  regionsFromLegacyEndpoint?: boolean;
}

export function providerOf(infra: { cloud_provider?: string | null }): CloudProvider {
  return adapterFor(infra.cloud_provider).id;
}

/** A Preview compute target (the VM kinds) is Preview on any provider; otherwise the provider's status applies. */
export function statusOf(infra: { cloud_provider?: string | null; provider_status?: string | null; compute_type?: string | null }): ProviderStatus {
  if (COMPUTE_REGISTRY[infra.compute_type as ComputeType]?.preview === true) return 'preview';
  return isProviderStatus(infra.provider_status) ? infra.provider_status : adapterFor(infra.cloud_provider).status;
}

export function regionOf(infra: { region?: string | null; metadata?: { aws_region?: string } | null }): string | undefined {
  return infra.region || infra.metadata?.aws_region || undefined;
}

export function computeLabel(computeType: string): string {
  return COMPUTE_REGISTRY[computeType as ComputeType]?.label ?? computeType;
}

export function computeEndpoint(computeType: string): { label: string; scheme: 'http' | 'https' } {
  const d = COMPUTE_REGISTRY[computeType as ComputeType];
  return d ? { label: d.endpointLabel, scheme: d.endpointScheme } : { label: 'Endpoint', scheme: 'http' };
}

/** Names where an app URL is served from: the compute's CDN when the URL is on it, else its endpoint. */
export function urlSourceLabel(computeType: string, url: string): string {
  const d = COMPUTE_REGISTRY[computeType as ComputeType];
  let host = '';
  try {
    host = new URL(url).hostname;
  } catch {
    host = '';
  }
  if (d?.cdn && host.endsWith(d.cdn.hostSuffix)) return d.cdn.label;
  return computeEndpoint(computeType).label;
}

export function provisionMinutes(computeType: string): string | undefined {
  return COMPUTE_REGISTRY[computeType as ComputeType]?.provisionMinutes;
}

export function computeKind(computeType: string): ComputeKind | undefined {
  return COMPUTE_REGISTRY[computeType as ComputeType]?.kind;
}

export function computeSizing(computeType: string): 'managed' | 'machine' {
  return COMPUTE_REGISTRY[computeType as ComputeType]?.sizing ?? 'managed';
}

export function computeMachineSizes(computeType: string): MachineSizeSpec[] {
  return COMPUTE_REGISTRY[computeType as ComputeType]?.machineSizes ?? [];
}

export function computeCosts(computeType: string): 'actual' | 'estimate' {
  return COMPUTE_REGISTRY[computeType as ComputeType]?.costs ?? 'actual';
}

export function computeSupportsDatabases(computeType: string): boolean {
  return COMPUTE_REGISTRY[computeType as ComputeType]?.databases ?? true;
}

export function computeBlurb(computeType: string): string {
  return COMPUTE_REGISTRY[computeType as ComputeType]?.blurb ?? '';
}

type RawRegion = string | { value?: string; id?: string; label?: string };
type RawProvider = {
  id?: string;
  label?: string;
  status?: string;
  available?: boolean;
  regions?: RawRegion[];
  compute?: { id?: string; label?: string; kind?: string; status?: string; enabled?: boolean; databases?: boolean; baseline_cost?: unknown; app_kinds?: unknown }[];
  databases?: { engine?: string; label?: string; versions?: unknown; instance_classes?: unknown }[];
  default_compute?: string;
  discovery?: boolean;
  onboarding?: { script?: string; shell?: string };
};

function stringList(v: unknown): string[] | undefined {
  return Array.isArray(v) && v.length > 0 && v.every((x) => typeof x === 'string') ? (v as string[]) : undefined;
}

function normalizeRegion(r: RawRegion): AwsRegion | null {
  if (typeof r === 'string') return { value: r, label: r };
  const value = r.value ?? r.id;
  return value ? { value, label: r.label ?? value } : null;
}

function normalizeProvider(raw: RawProvider): ProviderCapability | null {
  if (!isCloudProvider(raw.id)) return null;
  const adapter = adapterFor(raw.id);
  const compute = (raw.compute ?? [])
    .filter((c) => typeof c.id === 'string' && c.id in COMPUTE_REGISTRY)
    .map((c) => {
      const d = COMPUTE_REGISTRY[c.id as ComputeType]!;
      const kind: ComputeKind = isComputeKind(c.kind) ? c.kind : d.kind;
      const status: ProviderStatus = isProviderStatus(c.status) ? c.status : d.preview ? 'preview' : adapter.status;
      return { id: c.id as ComputeType, label: c.label || d.label, kind, status, enabled: c.enabled !== false, databases: typeof c.databases === 'boolean' ? c.databases : undefined, baselineCost: c.baseline_cost, appKinds: stringList(c.app_kinds) ?? ['web'] };
    });
  const databases = (raw.databases ?? [])
    .filter((d): d is { engine: string; label?: string; versions?: unknown; instance_classes?: unknown } => typeof d.engine === 'string')
    .map((d) => ({
      engine: d.engine,
      label: d.label || adapter.databases[d.engine]?.label || d.engine,
      versions: stringList(d.versions),
      instanceClasses: stringList(d.instance_classes),
    }));
  return {
    id: adapter.id,
    label: raw.label || adapter.label,
    status: isProviderStatus(raw.status) ? raw.status : adapter.status,
    available: raw.available !== false,
    regions: (raw.regions ?? []).map(normalizeRegion).filter((r): r is AwsRegion => r !== null),
    compute,
    databases: databases.length > 0 ? databases : Object.entries(adapter.databases).map(([engine, d]) => ({ engine, label: d.label })),
    defaultCompute: compute.find((c) => c.id === raw.default_compute)?.id,
    discovery: raw.discovery === true,
    onboarding: {
      script: raw.onboarding?.script || adapter.onboarding.script,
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
  const fallback = normalizeProvider({
    id: DEFAULT_PROVIDER,
    status: 'ga',
    compute: legacy.map((c) => ({ id: c.value, enabled: c.enabled })),
  });
  return fallback ? [{ ...fallback, regionsFromLegacyEndpoint: true }] : [];
}
