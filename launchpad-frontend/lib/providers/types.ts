import type { CloudProvider, ComputeKind, ComputeType, ProviderIdentity, ProviderTrust } from '@/types/infrastructure';
import type { BrandMark } from './marks';

export type OnboardingVariant = 'bootstrap' | 'refresh';

export interface ScriptEnvSource {
  id: string;
  code: string;
  compute_type: string;
  region?: string | null;
  platform_account_id?: string | null;
  platform_user?: string | null;
  is_mock?: boolean;
  consent?: { client_id: string } | null;
  provider_trust?: ProviderTrust | null;
  provider_identity?: ProviderIdentity | null;
}

export interface MachineSizeSpec {
  id: string;
  vcpu: number;
  memoryGb: number;
}

export interface ComputeDescriptor {
  label: string;
  kind: ComputeKind;
  blurb: string;
  recommended?: boolean;
  costHint?: string;
  endpointLabel: string;
  endpointScheme: 'http' | 'https';
  cdn?: { label: string; hostSuffix: string };
  provisionMinutes?: string;
  sizing: 'managed' | 'machine';
  machineSizes?: MachineSizeSpec[];
  costs: 'actual' | 'estimate';
  databases: boolean;
  preview?: boolean;
}

export interface DatabaseEngineSpec {
  label: string;
  mark?: BrandMark;
  versions: string[];
  instanceClasses: string[];
  storage: boolean;
}

export interface ProviderFeatures {
  cloudFormation: boolean;
  evidencePack: boolean;
  exitExport: boolean;
  policyRefresh: boolean;
  reconnect: boolean;
}

export interface ProviderExportCopy {
  evidence: string;
  exit: string;
  exitContents: string;
}

export interface ProviderPolicyCopy {
  noun: string;
  resource: string;
  principal: string;
  denial: string;
}

export interface ConnectionSource {
  id: string;
  code: string;
  provider_identity?: ProviderIdentity | null;
}

export interface ProviderDisconnect {
  note: string;
  script?: { file: string; env: (infra: ConnectionSource) => string[] };
  commands?: (infra: ConnectionSource) => string[];
}

export interface TrustMigrationSource {
  provider_trust?: ProviderTrust | null;
}

export interface ConnectModes {
  default: string;
  options: string[];
}

export interface BootstrapEnvOptions {
  connectMode?: string;
}

export interface ProviderAdapter {
  id: CloudProvider;
  label: string;
  blurb: string;
  accountNoun: string;
  idLabel: string;
  idHint: string;
  idPlaceholder: string;
  idError: string;
  idPattern: RegExp;
  idMaxLength: number;
  idInputMode: 'numeric' | 'text';
  idWhere?: string;
  cloudShell: string;
  cloudShellUrl?: string;
  credentialsHint: string;
  defaultRegion: string;
  status: 'ga' | 'beta';
  recommended?: boolean;
  buildMinutes?: string;
  features: ProviderFeatures;
  exports: ProviderExportCopy;
  policy: ProviderPolicyCopy;
  identityFields: { key: keyof ProviderIdentity; label: string }[];
  disconnect: ProviderDisconnect;
  connectedHint: string;
  trustMigration?: {
    title: string;
    detail: string;
    action: string;
    applies: (infra: TrustMigrationSource) => boolean;
  };
  nextSteps?: string[];
  guideUrl: string;
  revokeUrl: string;
  shortLabel: string;
  mark: BrandMark;
  compute: Partial<Record<ComputeType, ComputeDescriptor>>;
  databases: Record<string, DatabaseEngineSpec>;
  createExtras: (region: string) => { metadata?: Record<string, string> };
  onboarding: {
    script: string;
    meta: Record<OnboardingVariant, { label: string; description: string }>;
    consent?: { title: string; description: string; action: string; granted: string };
    connectModes?: ConnectModes;
    bootstrapEnv: (infra: ScriptEnvSource, token: string, callbackUrl: string, options?: BootstrapEnvOptions) => string[];
    refreshEnv: (infra: ScriptEnvSource, apiKey: string, callbackUrl: string) => string[];
  };
}
