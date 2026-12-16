import type { CloudProvider, ComputeType } from '@/types/infrastructure';
import { aws } from './aws';
import { azure } from './azure';
import { byo } from './byo';
import { gcp } from './gcp';
import type { ComputeDescriptor, ProviderAdapter } from './types';

export { INTEGRATION_MARKS, MARKS } from './marks';
export type { BrandMark, MarkId } from './marks';

export type { BootstrapEnvOptions, ComputeDescriptor, ConnectModeOption, ConnectModes, ConnectionSource, ProviderDisconnect, DatabaseEngineSpec, OnboardingVariant, ProviderAdapter, ProviderExportCopy, ProviderFeatures, ProviderPolicyCopy, ScriptEnvSource } from './types';

export const PROVIDER_ADAPTERS: readonly ProviderAdapter[] = [aws, gcp, azure, byo];

const BY_ID = new Map<string, ProviderAdapter>(PROVIDER_ADAPTERS.map((a) => [a.id, a]));

export const DEFAULT_PROVIDER: CloudProvider = 'aws';

export function isCloudProvider(value: unknown): value is CloudProvider {
  return typeof value === 'string' && BY_ID.has(value);
}

export function adapterFor(raw: string | null | undefined): ProviderAdapter {
  return BY_ID.get((raw ?? '').toLowerCase()) ?? BY_ID.get(DEFAULT_PROVIDER)!;
}

export const COMPUTE_REGISTRY: Partial<Record<ComputeType, ComputeDescriptor & { provider: CloudProvider }>> = Object.fromEntries(
  PROVIDER_ADAPTERS.flatMap((a) =>
    Object.entries(a.compute).map(([id, d]) => [id, { ...d, provider: a.id }]),
  ),
);
