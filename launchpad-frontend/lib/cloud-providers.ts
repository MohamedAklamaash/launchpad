import type { AwsRegion, PlatformCapabilities } from '@/lib/api/infrastructures';
import { adapterFor, COMPUTE_REGISTRY, DEFAULT_PROVIDER, isCloudProvider } from '@/lib/providers';
import type { CloudProvider, ComputeKind, ComputeType } from '@/types/infrastructure';

export { adapterFor, isCloudProvider };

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
  regionsFromLegacyEndpoint?: boolean;
}

export function providerOf(infra: { cloud_provider?: string | null }): CloudProvider {
  return adapterFor(infra.cloud_provider).id;
}

export function isPreview(infra: { cloud_provider?: string | null; provider_status?: ProviderStatus | null }): boolean {
  return infra.provider_status ? infra.provider_status === 'preview' : adapterFor(infra.cloud_provider).previewByDefault;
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

export function provisionMinutes(computeType: string): string | undefined {
  return COMPUTE_REGISTRY[computeType as ComputeType]?.provisionMinutes;
}

export function computeKind(computeType: string): ComputeKind | undefined {
  return COMPUTE_REGISTRY[computeType as ComputeType]?.kind;
}

export function computeSizing(computeType: string): 'ladder' | 'range' {
  return COMPUTE_REGISTRY[computeType as ComputeType]?.sizing ?? 'ladder';
}

export function computeCosts(computeType: string): 'actual' | 'estimate' {
  return COMPUTE_REGISTRY[computeType as ComputeType]?.costs ?? 'actual';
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
  const adapter = adapterFor(raw.id);
  const compute = (raw.compute ?? [])
    .filter((c) => typeof c.id === 'string' && c.id in COMPUTE_REGISTRY)
    .map((c) => {
      const d = COMPUTE_REGISTRY[c.id as ComputeType]!;
      const kind: ComputeKind = c.kind === 'kubernetes' || c.kind === 'containers' ? c.kind : d.kind;
      return { id: c.id as ComputeType, label: c.label || d.label, kind, enabled: c.enabled !== false };
    });
  const databases = (raw.databases ?? [])
    .filter((d): d is { engine: string; label?: string } => typeof d.engine === 'string')
    .map((d) => ({ engine: d.engine, label: d.label || d.engine }));
  return {
    id: adapter.id,
    label: raw.label || adapter.label,
    status: raw.status === 'preview' || raw.status === 'ga' ? raw.status : adapter.previewByDefault ? 'preview' : 'ga',
    available: raw.available !== false,
    regions: (raw.regions ?? []).map(normalizeRegion).filter((r): r is AwsRegion => r !== null),
    compute,
    databases: databases.length > 0 ? databases : Object.entries(adapter.databases).map(([engine, d]) => ({ engine, label: d.label })),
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
