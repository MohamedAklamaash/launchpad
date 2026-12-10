import type { ProviderAdapter } from './types';

export const aws: ProviderAdapter = {
  id: 'aws',
  label: 'AWS',
  blurb: 'One IAM role in your account. ECS Fargate or EKS.',
  accountNoun: 'AWS account',
  idLabel: 'AWS account ID',
  idHint: '12 digits',
  idPlaceholder: '123456789012',
  idError: 'Enter the 12-digit account ID, numbers only.',
  idPattern: /^\d{12}$/,
  idMaxLength: 12,
  idInputMode: 'numeric',
  cloudShell: 'AWS CloudShell',
  credentialsHint: 'a shell with AWS credentials for account',
  defaultRegion: 'us-east-1',
  previewByDefault: false,
  supportsCloudFormation: true,
  connectedHint: 'Provisioning has started. It takes about 5-10 minutes on Fargate and 15-20 on EKS.',
  mark: { fill: '#232f3e', ink: '#ffffff', text: 'aws', size: 9.5 },
  compute: {
    ecs_fargate: { label: 'ECS Fargate', kind: 'containers', blurb: 'Serverless containers on ECS' },
    eks: { label: 'EKS', kind: 'kubernetes', blurb: 'EKS Auto Mode cluster' },
  },
  defaultDatabases: [
    { engine: 'postgres', label: 'PostgreSQL' },
    { engine: 'mysql', label: 'MySQL' },
    { engine: 'redis', label: 'Redis' },
    { engine: 'docdb', label: 'MongoDB (DocumentDB)' },
  ],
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
    },
    refreshEnv: (infra, apiKey, callbackUrl) => [
      `export LAUNCHPAD_INFRA_ID=${infra.id}`,
      `export LAUNCHPAD_CALLBACK_URL=${callbackUrl}`,
      `export LAUNCHPAD_API_KEY=${apiKey}`,
      `export LAUNCHPAD_EXPECTED_ACCOUNT_ID=${infra.code}`,
      `export LAUNCHPAD_COMPUTE_TYPE=${infra.compute_type}`,
      `export LAUNCHPAD_PLATFORM_ACCOUNT_ID=${infra.platform_account_id}`,
      `export LAUNCHPAD_PLATFORM_USER=${infra.platform_user}`,
    ],
  },
};
