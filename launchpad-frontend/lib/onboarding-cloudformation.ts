import { AwsComputeType } from "@/types/infrastructure";

export const CFN_STACK_REGION = "us-east-1";

export const CFN_ROLE_NAME = "LaunchpadDeploymentRole";

export function isCfnOnboardingEnabled(): boolean {
  return process.env.NEXT_PUBLIC_CFN_ONBOARDING_ENABLED === "true";
}

const EXTERNAL_IDS_QUICK_CREATE_CAP = 20;
const QUICK_CREATE_URL_LENGTH_CAP = 1800;

const TEMPLATE_FILENAME: Record<AwsComputeType, string> = {
  ecs_fargate: "launchpad-deployment-role.ecs-fargate.template.json",
  eks: "launchpad-deployment-role.eks.template.json",
};

export class CfnOnboardingMisconfigurationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "CfnOnboardingMisconfigurationError";
  }
}

let warnedAboutBaseUrl = false;

function getBaseUrl(): string | null {
  const raw = process.env.NEXT_PUBLIC_LAUNCHPAD_CFN_TEMPLATE_BASE_URL;
  if (!raw) return null;
  const trimmed = raw.trim().replace(/\/+$/, "");
  if (!trimmed) return null;

  try {
    const u = new URL(trimmed);
    if (u.protocol === "http:" && (u.hostname === "localhost" || u.hostname === "127.0.0.1")) {
      return trimmed;
    }
    if (u.protocol !== "https:") throw new Error("not https");
    const virtualHosted = /^[^.]+\.s3([.-][a-z0-9-]+)?\.amazonaws\.com$/i.test(u.hostname);
    const pathStyle = /^s3([.-][a-z0-9-]+)?\.amazonaws\.com$/i.test(u.hostname) && u.pathname.length > 1;
    if (virtualHosted || pathStyle) return trimmed;
    throw new Error("not an S3 URL shape");
  } catch {
  }

  if (!warnedAboutBaseUrl) {
    warnedAboutBaseUrl = true;
    console.warn(
      "[onboarding-cloudformation] NEXT_PUBLIC_LAUNCHPAD_CFN_TEMPLATE_BASE_URL rejected " +
        "— must be a virtual-hosted or path-style S3 URL (or http://localhost / " +
        "127.0.0.1 for dev). CloudFormation quick-create links will be unavailable.",
    );
  }
  return null;
}

export function getCfnOnboardingMisconfiguration(): string | null {
  const baseUrl = getBaseUrl();
  const ref = process.env.NEXT_PUBLIC_LAUNCHPAD_CFN_TEMPLATE_REF?.trim();
  if (!baseUrl && !ref) {
    return "CloudFormation template hosting isn't configured on this deployment yet.";
  }
  if (!baseUrl) {
    return (
      "NEXT_PUBLIC_LAUNCHPAD_CFN_TEMPLATE_BASE_URL must be set to the platform " +
      "template bucket's S3 URL. Contact your platform admin."
    );
  }
  if (!ref) {
    return (
      "NEXT_PUBLIC_LAUNCHPAD_CFN_TEMPLATE_REF must be set to the published template " +
      "ref. Contact your platform admin."
    );
  }
  return null;
}

export function resolveCfnTemplateUrl(computeType: AwsComputeType): string | null {
  const baseUrl = getBaseUrl();
  const ref = process.env.NEXT_PUBLIC_LAUNCHPAD_CFN_TEMPLATE_REF?.trim();
  if (!baseUrl || !ref) return null;
  return `${baseUrl}/${ref}/${TEMPLATE_FILENAME[computeType]}`;
}

export function widestComputeType(computeTypes: Iterable<AwsComputeType>): AwsComputeType {
  for (const c of computeTypes) {
    if (c === "eks") return "eks";
  }
  return "ecs_fargate";
}

export interface QuickCreateParams {
  computeType: AwsComputeType;
  externalIds: string[];
  platformAccountId: string;
  platformUser: string;
  stackName?: string;
}

export interface QuickCreateLink {
  url: string;
  templateUrl: string;
  stackName: string;
}

export function buildQuickCreateLink(params: QuickCreateParams): QuickCreateLink | null {
  if (params.externalIds.length === 0) return null;
  if (params.externalIds.length > EXTERNAL_IDS_QUICK_CREATE_CAP) return null;

  const templateUrl = resolveCfnTemplateUrl(params.computeType);
  if (!templateUrl) return null;

  const stackName = params.stackName?.trim() || CFN_ROLE_NAME;
  const query = new URLSearchParams({
    templateURL: templateUrl,
    stackName,
    param_ExternalIds: params.externalIds.join(","),
    param_LaunchpadPlatformAccountId: params.platformAccountId,
    param_LaunchpadPlatformUser: params.platformUser,
  });
  const url =
    `https://${CFN_STACK_REGION}.console.aws.amazon.com/cloudformation/home` +
    `?region=${CFN_STACK_REGION}#/stacks/quickcreate?${query.toString()}`;

  if (url.length > QUICK_CREATE_URL_LENGTH_CAP) return null;
  return { url, templateUrl, stackName };
}

export function buildStackInfoUrl(stackName: string): string {
  const encoded = encodeURIComponent(stackName);
  return (
    `https://${CFN_STACK_REGION}.console.aws.amazon.com/cloudformation/home` +
    `?region=${CFN_STACK_REGION}#/stacks/stackinfo?stackId=${encoded}`
  );
}
