import { withScriptDownloads } from "@/lib/script-downloads";
import { adapterFor, type OnboardingVariant, type ScriptEnvSource } from "@/lib/providers";
import { adapterFor, type BootstrapEnvOptions, type OnboardingVariant, type ScriptEnvSource } from "@/lib/providers";

export type { OnboardingVariant };

const DEFAULT_SCRIPT_REPO = "MohamedAklamaash/launchpad";

const DEFAULT_LOCAL_PATH = "./app_scripts";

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

export type BootstrapEnvSource = ScriptEnvSource & { cloud_provider?: string | null };

export type RefreshEnvSource = BootstrapEnvSource;

export function buildBootstrapEnvExports(
  infra: BootstrapEnvSource,
  onboardingToken: string,
  callbackUrl: string,
  options?: BootstrapEnvOptions,
): string[] {
  return adapterFor(infra.cloud_provider).onboarding.bootstrapEnv(infra, onboardingToken, callbackUrl, options);
}

export function buildRefreshEnvExports(
  infra: RefreshEnvSource,
  apiKey: string,
  callbackUrl: string,
): string[] {
  return adapterFor(infra.cloud_provider).onboarding.refreshEnv(infra, apiKey, callbackUrl);
}

export function resolveOnboardingScript(
  variant: OnboardingVariant,
  envExports: string[] = [],
  cloudProvider: string | null = null,
): ResolvedScript {
  const local = isLocalEnvironment();
  const base = local ? DEFAULT_LOCAL_PATH : resolveRemoteBaseUrl();
  const { script: file, meta } = adapterFor(cloudProvider).onboarding;

  return {
    label: meta[variant].label,
    description: meta[variant].description,
    invocation: buildScriptInvocation(envExports, file),
    inspectFirstInvocation: buildInspectFirstInvocation(envExports, file),
    location: `${base}/${file}`,
    locationIsUrl: !local,
  };
}

export function resolveScriptCommand(file: string, envExports: string[]): { invocation: string; location: string; locationIsUrl: boolean } {
  const local = isLocalEnvironment();
  const base = local ? DEFAULT_LOCAL_PATH : resolveRemoteBaseUrl();
  return { invocation: buildScriptInvocation(envExports, file), location: `${base}/${file}`, locationIsUrl: !local };
}

/** Puts a download of the pinned removal script(s) a command names in front of it. Throws when the script ref is unset (see getOnboardingMisconfiguration). */
export function withPinnedScriptDownloads(command: string): string {
  return withScriptDownloads(command, isLocalEnvironment() ? null : resolveRemoteBaseUrl());
}
