const DEFAULT_SCRIPT_REPO = "MohamedAklamaash/launchpad";

const DEFAULT_LOCAL_PATH = "./app_scripts";

const SCRIPT_FILE = "create_aws_role.sh";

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

function buildScriptInvocation(envExports: string[]): string {
  const lines = [...envExports];
  if (isLocalEnvironment()) {
    lines.push(`bash ${DEFAULT_LOCAL_PATH}/${SCRIPT_FILE}`);
  } else {
    lines.push(`curl -fsSL ${resolveRemoteBaseUrl()}/${SCRIPT_FILE} | bash`);
  }
  return lines.join("\n");
}

function buildInspectFirstInvocation(envExports: string[]): string | null {
  if (isLocalEnvironment()) return null;
  return [
    ...envExports,
    `curl -fsSLO ${resolveRemoteBaseUrl()}/${SCRIPT_FILE}`,
    `less ${SCRIPT_FILE}`,
    `bash ${SCRIPT_FILE}`,
  ].join("\n");
}

export interface BootstrapEnvSource {
  id: string;
  code: string;
  compute_type: string;
  platform_account_id: string;
  platform_user: string;
  is_mock?: boolean;
}

export function buildBootstrapEnvExports(
  infra: BootstrapEnvSource,
  onboardingToken: string,
  callbackUrl: string,
): string[] {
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
  platform_account_id: string;
  platform_user: string;
}

export function buildRefreshEnvExports(
  infra: RefreshEnvSource,
  apiKey: string,
  callbackUrl: string,
): string[] {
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

export function resolveOnboardingScript(
  variant: OnboardingVariant,
  envExports: string[] = [],
): ResolvedScript {
  const local = isLocalEnvironment();
  const base = local ? DEFAULT_LOCAL_PATH : resolveRemoteBaseUrl();

  const meta: Record<OnboardingVariant, { label: string; description: string }> = {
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
    invocation: buildScriptInvocation(envExports),
    inspectFirstInvocation: buildInspectFirstInvocation(envExports),
    location: `${base}/${SCRIPT_FILE}`,
    locationIsUrl: !local,
  };
}
