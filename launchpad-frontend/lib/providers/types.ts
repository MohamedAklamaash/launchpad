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
  /** One plain-words line: what it is and who it is for. Shown under the option in the wizard. */
  blurb: string;
  /** Preselected and chipped "Recommended" in the wizard. At most one per provider. */
  recommended?: boolean;
  /** What the customer's cloud bills for this target before any app runs. Shown before Create. */
  costHint?: string;
  endpointLabel: string;
  endpointScheme: 'http' | 'https';
  /** The CDN in the customer's account that serves the default HTTPS app URL once the
   * infrastructure's policy grants it (AWS: CloudFront). Recognised by its host suffix. */
  cdn?: { label: string; hostSuffix: string };
  provisionMinutes?: string;
  /** "managed": serverless or managed Kubernetes, sized by Launchpad, so the app form never asks for CPU or memory.
   *  "machine": a VM target; the app form asks for one of `machineSizes`. Mirrors shared/cloud_catalog.py. */
  sizing: 'managed' | 'machine';
  machineSizes?: MachineSizeSpec[];
  costs: 'actual' | 'estimate';
  databases: boolean;
  /** Preview on every provider: no real runtime yet (the VM targets). */
  preview?: boolean;
}

export interface DatabaseEngineSpec {
  label: string;
  /** The engine's own mark (PostgreSQL, MySQL, Redis, MongoDB), from `marks.ts`. */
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
  /** Show setup command keeps working after onboarding: re-running the connect script replaces the
   *  stored credential and identity in place (a revoked token, a new registry, another ingress namespace). */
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

/** The ways the customer's account or cluster can be reached, when a provider offers more than
 * one. Ids and the default only: the wording lives with the picker component, out of the shared chunk. */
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
  /** Where to find the id, one sentence, shown under the field in the wizard. */
  idWhere?: string;
  cloudShell: string;
  /** Where to open that shell, when it is a hosted one. */
  cloudShellUrl?: string;
  credentialsHint: string;
  defaultRegion: string;
  /** GA or Beta (live and real-capable, not yet verified on a real account); the capabilities API overrides it. */
  status: 'ga' | 'beta';
  /** The provider to preselect and chip "Recommended" in the wizard. */
  recommended?: boolean;
  /** Usual first build plus rollout, as a range in minutes ("3 to 6"). Shown while a deploy runs. */
  buildMinutes?: string;
  features: ProviderFeatures;
  exports: ProviderExportCopy;
  policy: ProviderPolicyCopy;
  identityFields: { key: keyof ProviderIdentity; label: string }[];
  disconnect: ProviderDisconnect;
  connectedHint: string;
  /** Shown on the infrastructure page when the account can move to a safer trust mode. */
  trustMigration?: {
    title: string;
    detail: string;
    action: string;
    applies: (infra: TrustMigrationSource) => boolean;
  };
  /** Replaces the wizard's generic "what happens next" copy when the provider is not a cloud account. */
  nextSteps?: string[];
  guideUrl: string;
  revokeUrl: string;
  shortLabel: string;
  /** The provider's official mark as path data (`marks.ts`); rendered by `ProviderMark`. */
  mark: BrandMark;
  compute: Partial<Record<ComputeType, ComputeDescriptor>>;
  databases: Record<string, DatabaseEngineSpec>;
  createExtras: (region: string) => { metadata?: Record<string, string> };
  onboarding: {
    script: string;
    meta: Record<OnboardingVariant, { label: string; description: string }>;
    /** Copy for the admin-consent step, shown when the create response carries a consent link. */
    consent?: { title: string; description: string; action: string; granted: string };
    /** Offered before the connect command when the provider can be reached more than one way. */
    connectModes?: ConnectModes;
    bootstrapEnv: (infra: ScriptEnvSource, token: string, callbackUrl: string, options?: BootstrapEnvOptions) => string[];
    refreshEnv: (infra: ScriptEnvSource, apiKey: string, callbackUrl: string) => string[];
  };
}
