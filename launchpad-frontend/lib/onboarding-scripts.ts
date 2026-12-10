import type { CloudProvider } from "@/types/infrastructure";

const DEFAULT_SCRIPT_REPO = "MohamedAklamaash/launchpad";

const DEFAULT_LOCAL_PATH = "./app_scripts";

const SCRIPT_FILE: Record<CloudProvider, string> = {
  aws: "create_aws_role.sh",
  gcp: "create_gcp_service_account.sh",
  azure: "create_azure_service_principal.sh",
};

function providerKey(raw: string | null | undefined): CloudProvider {
  const p = (raw ?? "").toLowerCase();
  return p === "gcp" || p === "azure" ? p : "aws";
}

export type OnboardingVariant = "bootstrap" | "refresh";

export interface ResolvedScript {
  label: string;
  description: string;
  invocation: string;
  inspectFirstInvocation: string | null;
  location: string;
  locationIsUrl: boolean;
}

let warnedAboutOverride = false;

function getOverrideBaseUrl(): string | null {
  const raw = process.env.NEXT_PUBLIC_LAUNCHPAD_SCRIPT_BASE_URL;
  if (!raw) return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;

  try {
    const u = new URL(trimmed);
    if (u.protocol === "https:") return trimmed.replace(/\/+$/, "");
    if (
      u.protocol === "http:" &&
      (u.hostname === "localhost" || u.hostname === "127.0.0.1")
    ) {
      return trimmed.replace(/\/+$/, "");
    }
  } catch {
  }

  if (!warnedAboutOverride) {
    warnedAboutOverride = true;
    console.warn(
      "[onboarding-scripts] NEXT_PUBLIC_LAUNCHPAD_SCRIPT_BASE_URL " +
        "rejected — must be https:// or http://localhost (or http://127.0.0.1). " +
        "Falling back to the pinned production URL.",
    );
  }
  return null;
}

export class OnboardingMisconfigurationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "OnboardingMisconfigurationError";
  }
}

export function getOnboardingMisconfiguration(): string | null {
  if (isLocalEnvironment()) return null;
  if (getOverrideBaseUrl() !== null) return null;
  const ref = process.env.NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF?.trim();
  if (!ref) {
    return (
      "NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF must be set to a pinned commit SHA " +
      "or signed tag. Contact your platform admin."
    );
  }
  return null;
}

function composeProdBaseUrl(): string {
  const ref = process.env.NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF?.trim();
  const repo =
    process.env.NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REPO?.trim() || DEFAULT_SCRIPT_REPO;
  if (!ref) {
    throw new OnboardingMisconfigurationError(
      "NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF must be set to a commit SHA or " +
        "signed tag in production builds — refusing to fall back to a " +
        "moving target. See lib/onboarding-scripts.ts.",
    );
  }
  return `https://raw.githubusercontent.com/${repo}/${ref}/app_scripts`;
}

function isLocalEnvironment(): boolean {
  if (getOverrideBaseUrl() !== null) return false;
  return process.env.NODE_ENV !== "production";
}

function resolveRemoteBaseUrl(): string {
  const override = getOverrideBaseUrl();
  if (override !== null) return override.replace(/\/+$/, "");
  return composeProdBaseUrl().replace(/\/+$/, "");
}

function buildScriptInvocation(envExports: string[], file: string): string {
  const lines = [...envExports];
  if (isLocalEnvironment()) {
    lines.push(`bash ${DEFAULT_LOCAL_PATH}/${file}`);
  } else {
    lines.push(`curl -fsSL ${resolveRemoteBaseUrl()}/${file} | bash`);
  }
  return lines.join("\n");
}

function buildInspectFirstInvocation(envExports: string[], file: string): string | null {
  if (isLocalEnvironment()) return null;
  return [
    ...envExports,
    `curl -fsSLO ${resolveRemoteBaseUrl()}/${file}`,
    `less ${file}`,
    `bash ${file}`,
  ].join("\n");
}

export interface BootstrapEnvSource {
  id: string;
  code: string;
  compute_type: string;
  platform_account_id: string | null;
  platform_user: string | null;
  is_mock?: boolean;
  cloud_provider?: string | null;
  region?: string | null;
}

function providerExports(infra: { id: string; code: string; compute_type: string; cloud_provider?: string | null; region?: string | null }, provider: CloudProvider): string[] {
  const idLine =
    provider === "gcp"
      ? `export LAUNCHPAD_GCP_PROJECT_ID=${infra.code}`
      : `export LAUNCHPAD_AZURE_SUBSCRIPTION_ID=${infra.code}`;
  return [
    `export LAUNCHPAD_PROVIDER=${provider}`,
    idLine,
    `export LAUNCHPAD_COMPUTE_TYPE=${infra.compute_type}`,
    `export LAUNCHPAD_REGION=${infra.region ?? ""}`,
  ];
}

export function buildBootstrapEnvExports(
  infra: BootstrapEnvSource,
  onboardingToken: string,
  callbackUrl: string,
): string[] {
  const provider = providerKey(infra.cloud_provider);
  if (provider !== "aws") {
    const exports = [
      `export LAUNCHPAD_INFRA_ID=${infra.id}`,
      `export LAUNCHPAD_CALLBACK_URL=${callbackUrl}`,
      `export LAUNCHPAD_ONBOARDING_TOKEN=${onboardingToken}`,
      ...providerExports(infra, provider),
    ];
    if (infra.is_mock) exports.push(`export LAUNCHPAD_MOCK=1`);
    return exports;
  }
  const exports = [
    `export LAUNCHPAD_INFRA_ID=${infra.id}`,
    `export LAUNCHPAD_CALLBACK_URL=${callbackUrl}`,
    `export LAUNCHPAD_ONBOARDING_TOKEN=${onboardingToken}`,
    `export LAUNCHPAD_EXTERNAL_ID=${infra.id}`,
    `export LAUNCHPAD_EXPECTED_ACCOUNT_ID=${infra.code}`,
    `export LAUNCHPAD_COMPUTE_TYPE=${infra.compute_type}`,
    `export LAUNCHPAD_PLATFORM_ACCOUNT_ID=${infra.platform_account_id}`,
    `export LAUNCHPAD_PLATFORM_USER=${infra.platform_user}`,
  ];
  if (infra.is_mock) {
    exports.push(`export LAUNCHPAD_MOCK=1`, `export LAUNCHPAD_ACCOUNT_ID=${infra.code}`);
  }
  return exports;
}

export interface RefreshEnvSource {
  id: string;
  code: string;
  compute_type: string;
  platform_account_id: string | null;
  platform_user: string | null;
  cloud_provider?: string | null;
  region?: string | null;
}

export function buildRefreshEnvExports(
  infra: RefreshEnvSource,
  apiKey: string,
  callbackUrl: string,
): string[] {
  const provider = providerKey(infra.cloud_provider);
  if (provider !== "aws") {
    return [
      `export LAUNCHPAD_INFRA_ID=${infra.id}`,
      `export LAUNCHPAD_CALLBACK_URL=${callbackUrl}`,
      `export LAUNCHPAD_API_KEY=${apiKey}`,
      ...providerExports(infra, provider),
    ];
  }
  return [
    `export LAUNCHPAD_INFRA_ID=${infra.id}`,
    `export LAUNCHPAD_CALLBACK_URL=${callbackUrl}`,
    `export LAUNCHPAD_API_KEY=${apiKey}`,
    `export LAUNCHPAD_EXPECTED_ACCOUNT_ID=${infra.code}`,
    `export LAUNCHPAD_COMPUTE_TYPE=${infra.compute_type}`,
    `export LAUNCHPAD_PLATFORM_ACCOUNT_ID=${infra.platform_account_id}`,
    `export LAUNCHPAD_PLATFORM_USER=${infra.platform_user}`,
  ];
}

const PROVIDER_SCRIPT_META: Record<"gcp" | "azure", Record<OnboardingVariant, { label: string; description: string }>> = {
  gcp: {
    bootstrap: {
      label: "Bootstrap script",
      description:
        "Creates a Launchpad service account in your GCP project, grants it the roles Launchpad needs there, and notifies Launchpad when ready.",
    },
    refresh: {
      label: "Refresh roles script",
      description:
        "Re-applies the latest role grants to the Launchpad service account in your GCP project. Re-run this if deployments fail with a permission error.",
    },
  },
  azure: {
    bootstrap: {
      label: "Bootstrap script",
      description:
        "Creates a Launchpad service principal with a custom role scoped to one resource group in your Azure subscription, and notifies Launchpad when ready.",
    },
    refresh: {
      label: "Refresh role script",
      description:
        "Re-applies the latest custom role definition to the Launchpad service principal. Re-run this if deployments fail with an authorization error.",
    },
  },
};

export function resolveOnboardingScript(
  variant: OnboardingVariant,
  envExports: string[] = [],
  cloudProvider: string | null = "aws",
): ResolvedScript {
  const local = isLocalEnvironment();
  const base = local ? DEFAULT_LOCAL_PATH : resolveRemoteBaseUrl();
  const provider = providerKey(cloudProvider);
  const file = SCRIPT_FILE[provider];

  const meta: Record<OnboardingVariant, { label: string; description: string }> = provider !== "aws" ? PROVIDER_SCRIPT_META[provider] : {
    bootstrap: {
      label: "Bootstrap script",
      description:
        "Creates LaunchpadDeploymentRole in your AWS account and notifies Launchpad when ready.",
    },
    refresh: {
      label: "Refresh policy script",
      description:
        "Re-applies the latest LaunchpadDeploymentPolicy and refreshes the trust policy in your AWS account. Re-run this if deployments fail with an AccessDenied error after onboarding.",
    },
  };

  return {
    label: meta[variant].label,
    description: meta[variant].description,
    invocation: buildScriptInvocation(envExports, file),
    inspectFirstInvocation: buildInspectFirstInvocation(envExports, file),
    location: `${base}/${file}`,
    locationIsUrl: !local,
  };
}
