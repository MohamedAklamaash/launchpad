import { MARKS } from './marks';
import type { ProviderAdapter, ScriptEnvSource } from './types';

// The script's read-only account preflight checks this region (SCP access, quotas, leftovers)
// before it changes anything; without it the preflight is skipped. Only a well-formed region
// name is ever pasted into the shell command.
function regionEnv(infra: ScriptEnvSource): string[] {
  const region = infra.region ?? '';
  return /^[a-z]{2}(-gov)?-[a-z]+-\d$/.test(region) ? [`export LAUNCHPAD_REGION=${region}`] : [];
}

function trustEnv(infra: ScriptEnvSource): string[] {
  const trust = infra.provider_trust;
  if (trust?.default_mode === 'web_identity') {
    // The platform user, when this deployment still has one, names the ExternalId statement the script
    // must keep for infrastructures on the same role that have not switched yet.
    const legacyPrincipal =
      infra.platform_account_id && infra.platform_user
        ? [`export LAUNCHPAD_PLATFORM_ACCOUNT_ID=${infra.platform_account_id}`, `export LAUNCHPAD_PLATFORM_USER=${infra.platform_user}`]
        : [];
    return ['export LAUNCHPAD_TRUST_MODE=web_identity', `export LAUNCHPAD_OIDC_ISSUER=${trust.issuer ?? ""}`, ...legacyPrincipal];
  }
  return [
    `export LAUNCHPAD_PLATFORM_ACCOUNT_ID=${infra.platform_account_id}`,
    `export LAUNCHPAD_PLATFORM_USER=${infra.platform_user}`,
    ...(trust?.issuer ? [`export LAUNCHPAD_OIDC_ISSUER=${trust.issuer ?? ""}`] : []),
  ];
}

export const aws: ProviderAdapter = {
  id: 'aws',
  label: 'AWS',
  blurb: 'One IAM role in your account. ECS Fargate, EKS or an EC2 Docker host.',
  accountNoun: 'AWS account',
  idLabel: 'AWS account ID',
  idHint: '12 digits',
  idPlaceholder: '123456789012',
  idError: 'Enter the 12-digit account ID, numbers only.',
  idPattern: /^\d{12}$/,
  idMaxLength: 12,
  idInputMode: 'numeric',
  idWhere: 'Top-right account menu in the AWS console, or run aws sts get-caller-identity in CloudShell.',
  cloudShell: 'AWS CloudShell',
  cloudShellUrl: 'https://console.aws.amazon.com/cloudshell/home',
  credentialsHint: 'a shell with AWS credentials for account',
  defaultRegion: 'us-east-1',
  status: 'ga',
  recommended: true,
  buildMinutes: '3 to 6',
  features: { cloudFormation: true, evidencePack: true, exitExport: true, policyRefresh: true, reconnect: false },
  exports: {
    evidence: 'What Launchpad can do in your account, what it actually has, and where they differ.',
    exit: 'A read-only handover archive: inventory, revocation steps, Terraform and CI seed.',
    exitContents:
      'inventory and ARNs, revocation instructions, a Terraform bundle, redacted task definitions or Kubernetes manifests, the CI buildspec, and a list of GitHub webhooks to remove',
  },
  policy: {
    noun: 'IAM policy',
    resource: 'LaunchpadDeploymentPolicy',
    principal: 'Launchpad’s role',
    denial: 'AccessDenied',
  },
  identityFields: [{ key: 'account_id', label: 'AWS account ID' }],
  disconnect: {
    note: 'Destroy this infrastructure first, while Launchpad still has access to clean up. Then remove LaunchpadDeploymentRole and its policy. Your other resources are not touched.',
    script: { file: 'delete_aws_role.sh', env: (infra) => [`export LAUNCHPAD_INFRA_ID=${infra.id}`, `export LAUNCHPAD_EXPECTED_ACCOUNT_ID=${infra.code}`] },
  },
  guideUrl: 'https://github.com/MohamedAklamaash/launchpad/blob/main/docs/USER_ONBOARDING_GUIDE.md',
  revokeUrl: 'https://github.com/MohamedAklamaash/launchpad/blob/main/docs/IAM_POLICIES.md#revoking-access',
  connectedHint: 'Provisioning has started. It takes about 5-10 minutes on Fargate and 15-20 on EKS.',
  trustMigration: {
    title: 'Switch to keyless trust',
    detail:
      'Re-running the Refresh policy command moves this account to Launchpad’s own OIDC issuer, so Launchpad no longer uses an IAM user’s keys to reach it. Nothing else changes: same role, same permissions. Once Launchpad confirms it can assume the role the new way, the old ExternalId trust is removed.',
    action: 'Refresh policy',
    applies: (infra) => infra.provider_trust?.default_mode === 'web_identity' && infra.provider_trust.mode !== 'web_identity',
  },
  shortLabel: 'AWS',
  mark: MARKS.aws,
  compute: {
    ecs_fargate: { label: 'ECS Fargate', kind: 'containers', blurb: 'Serverless containers: no servers to manage, you pay per running task. The simplest way to run a web app.', recommended: true, costHint: 'About $2.60 a day from your AWS account while idle (NAT gateway, load balancer, public IPs), plus what your apps use', endpointLabel: 'Load balancer', endpointScheme: 'http', cdn: { label: 'CloudFront', hostSuffix: '.cloudfront.net' }, provisionMinutes: '5 to 10', sizing: 'managed', costs: 'actual', databases: true },
    eks: { label: 'EKS', kind: 'kubernetes', blurb: 'A managed Kubernetes cluster that adds and removes nodes itself. For teams already running on Kubernetes.', costHint: 'Adds the EKS control plane, about $72 a month, plus the nodes your apps need', endpointLabel: 'Load balancer', endpointScheme: 'http', provisionMinutes: '15 to 20', sizing: 'managed', costs: 'estimate', databases: false },
    ec2: { label: 'EC2 (Docker host)', kind: 'vm', blurb: 'One virtual machine per app running Docker, reachable at its public DNS name over HTTP (no load balancer or TLS). Beta: run once on a real AWS account.', endpointLabel: 'Instance host', endpointScheme: 'http', sizing: 'machine', machineSizes: [{ id: 't3.small', vcpu: 2, memoryGb: 2 }, { id: 't3.medium', vcpu: 2, memoryGb: 4 }, { id: 't3.large', vcpu: 2, memoryGb: 8 }, { id: 't3.xlarge', vcpu: 4, memoryGb: 16 }], costs: 'estimate', databases: false },
  },
  databases: {
    postgres: { label: 'PostgreSQL', mark: MARKS.postgresql, versions: ['17', '16', '15'], instanceClasses: ['db.t3.micro', 'db.t3.small', 'db.t3.medium', 'db.r6g.large'], storage: true },
    mysql: { label: 'MySQL', mark: MARKS.mysql, versions: ['8.4', '8.0'], instanceClasses: ['db.t3.micro', 'db.t3.small', 'db.t3.medium', 'db.r6g.large'], storage: true },
    redis: { label: 'Redis', mark: MARKS.redis, versions: ['7.1'], instanceClasses: ['cache.t3.micro', 'cache.t3.small', 'cache.t3.medium', 'cache.r6g.large'], storage: false },
    docdb: { label: 'MongoDB (DocumentDB)', mark: MARKS.mongodb, versions: ['5.0.0'], instanceClasses: ['db.t3.medium', 'db.r6g.large'], storage: true },
  },
  createExtras: (region) => ({ metadata: { aws_region: region } }),
  onboarding: {
    script: 'create_aws_role.sh',
    meta: {
      bootstrap: {
        label: 'Bootstrap script',
        description: 'Creates LaunchpadDeploymentRole in your AWS account and notifies Launchpad when ready.',
      },
      refresh: {
        label: 'Refresh policy script',
        description:
          'Re-applies the latest LaunchpadDeploymentPolicy and refreshes the trust policy in your AWS account. Re-run this if deployments fail with an AccessDenied error after onboarding.',
      },
    },
    bootstrapEnv: (infra, token, callbackUrl) => {
      const exports = [
        `export LAUNCHPAD_INFRA_ID=${infra.id}`,
        `export LAUNCHPAD_CALLBACK_URL=${callbackUrl}`,
        `export LAUNCHPAD_ONBOARDING_TOKEN=${token}`,
        ...(infra.provider_trust?.default_mode === 'web_identity' ? [] : [`export LAUNCHPAD_EXTERNAL_ID=${infra.id}`]),
        `export LAUNCHPAD_EXPECTED_ACCOUNT_ID=${infra.code}`,
        `export LAUNCHPAD_COMPUTE_TYPE=${infra.compute_type}`,
        ...regionEnv(infra),
        ...trustEnv(infra),
      ];
      if (infra.is_mock) {
        exports.push(`export LAUNCHPAD_MOCK=1`, `export LAUNCHPAD_ACCOUNT_ID=${infra.code}`);
      }
      return exports;
    },
    refreshEnv: (infra, apiKey, callbackUrl) => [
      `export LAUNCHPAD_INFRA_ID=${infra.id}`,
      `export LAUNCHPAD_CALLBACK_URL=${callbackUrl}`,
      `export LAUNCHPAD_API_KEY=${apiKey}`,
      `export LAUNCHPAD_EXPECTED_ACCOUNT_ID=${infra.code}`,
      `export LAUNCHPAD_COMPUTE_TYPE=${infra.compute_type}`,
      ...regionEnv(infra),
      ...trustEnv(infra),
    ],
  },
};
