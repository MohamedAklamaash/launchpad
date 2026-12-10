// Copy for the public pages. Every claim here is backed by code, a test, or a run recorded
// in plan/REAL-AWS-VALIDATION.md; the PR that introduced this file carries the
// claim-to-evidence table. Update STATUS_AS_OF whenever the status text changes.

export const STATUS_AS_OF = '2026-12-10';

export const REPO_URL = 'https://github.com/MohamedAklamaash/launchpad';
const BLOB = `${REPO_URL}/blob/main`;

export const LINKS = {
  repo: REPO_URL,
  script: `${BLOB}/app_scripts/create_aws_role.sh`,
  uninstallScript: `${BLOB}/app_scripts/delete_aws_role.sh`,
  policyJson: `${BLOB}/deployment-services/infrastructure-service/api/cloud_providers/aws/iam_policy/policy.json`,
  iamDoc: `${BLOB}/docs/IAM_POLICIES.md`,
  revokeDoc: `${BLOB}/docs/IAM_POLICIES.md#revoking-access`,
  onboardingDoc: `${BLOB}/docs/USER_ONBOARDING_GUIDE.md`,
  runtimeLogsDoc: `${BLOB}/docs/RUNTIME_LOGS.md`,
  securityPolicy: `${BLOB}/SECURITY.md`,
  newIssue: `${REPO_URL}/issues/new`,
} as const;

export const PROOF_TAGS = {
  real: 'Verified on real AWS',
  simulated: 'Tested on simulated AWS',
  beta: 'Beta',
} as const;

export type ProofTag = keyof typeof PROOF_TAGS;

export type Feature = {
  title: string;
  body: string;
  proof: readonly ProofTag[];
  proofNote?: string;
};

const CALLBACK_URL = `${process.env.NEXT_PUBLIC_API_GATEWAY_URL || 'https://<launchpad-host>'}/api/infrastructures/onboarding/callback`;

// Same variables, in the same order, as buildBootstrapEnvExports in lib/onboarding-scripts.ts.
export const ONBOARDING_COMMAND = [
  'export LAUNCHPAD_INFRA_ID=<infra-id>',
  `export LAUNCHPAD_CALLBACK_URL=${CALLBACK_URL}`,
  'export LAUNCHPAD_ONBOARDING_TOKEN=<one-time-token>',
  'export LAUNCHPAD_EXTERNAL_ID=<infra-id>',
  'export LAUNCHPAD_EXPECTED_ACCOUNT_ID=<your-aws-account-id>',
  'export LAUNCHPAD_COMPUTE_TYPE=ecs_fargate',
  'export LAUNCHPAD_PLATFORM_ACCOUNT_ID=<platform-account-id>',
  'export LAUNCHPAD_PLATFORM_USER=<platform-user>',
  'curl -fsSL https://raw.githubusercontent.com/MohamedAklamaash/launchpad/<pinned-ref>/app_scripts/create_aws_role.sh | bash',
].join('\n');

export const STEPS = [
  { title: 'Connect', body: 'Run one script in your AWS account. It creates one IAM role and its policy.' },
  { title: 'Provision', body: 'Launchpad builds the network, load balancer and cluster in your account with Terraform.' },
  { title: 'Push', body: 'Push to GitHub. Launchpad builds the image and deploys it into your account.' },
] as const;

export type Benefit = { title: string; body: string; proof?: readonly ProofTag[]; orgsOnly?: boolean };

export const BENEFITS: readonly Benefit[] = [
  {
    title: 'Your AWS, your data',
    body: 'Apps, databases, database credentials and app logs run in your account, on your AWS bill. We never host your apps.',
  },
  {
    title: 'Git push to deploy',
    body: 'Push a branch. Launchpad builds your Dockerfile and rolls it out.',
    proof: ['simulated'],
  },
  {
    title: 'Logs, rollback, databases built in',
    body: 'Live build and app logs, rollback with a preview, managed Postgres, MySQL, Redis and DocumentDB.',
    proof: ['simulated', 'beta'],
  },
  {
    title: 'Team roles',
    body: 'Owner, admin, developer and viewer, enforced on the server. Invite by email.',
    proof: ['simulated'],
    orgsOnly: true,
  },
] as const;

export const FEATURES: readonly Feature[] = [
  {
    title: 'Push to deploy',
    body: 'Pick a repository and branch. Pushes arrive through a GitHub webhook signed with a secret that belongs to that one app.',
    proof: ['simulated'],
    proofNote: 'Tested end to end on the live stack against simulated AWS. Real GitHub redelivery to a real AWS deploy has not been exercised yet.',
  },
  {
    title: 'Image builds on Launchpad’s builders',
    body: 'Kaniko on Launchpad-owned Fargate. Dockerfile only, private repositories, and a build context inside a monorepo. Only the finished image lands in your registry.',
    proof: ['real'],
  },
  {
    title: 'Live build logs',
    body: 'Follow a build line by line while it runs.',
    proof: ['real'],
  },
  {
    title: 'Runtime logs and metrics',
    body: 'Read a running app’s logs and CPU, memory, request and latency graphs without opening the AWS console.',
    proof: ['simulated', 'beta'],
  },
  {
    title: 'Rollback with a preview',
    body: 'Redeploy an earlier release from the history. The preview shows what will change before you confirm.',
    proof: ['simulated'],
  },
  {
    title: 'Managed databases',
    body: 'PostgreSQL 15–17, MySQL 8.0 and 8.4, Redis 7.1, DocumentDB 5.0, in private subnets with credentials in your Secrets Manager. Single-AZ: no high availability, no backup policy. RDS and DocumentDB are encrypted at rest and take a final snapshot on delete; Redis uses TLS in transit and has neither.',
    proof: ['real', 'simulated'],
    proofNote: 'PostgreSQL verified on real AWS. MySQL, Redis and DocumentDB tested on simulated AWS.',
  },
  {
    title: 'Environment variables',
    body: 'Set per app in the dashboard, encrypted at rest with Fernet in Launchpad’s database, applied on the next deploy.',
    proof: ['real'],
  },
  {
    title: 'Custom domains and TLS',
    body: 'Attach your own domain to an app with an ACM certificate in your account.',
    proof: ['simulated', 'beta'],
    proofNote: 'The platform DNS zone is not live in production yet.',
  },
  {
    title: 'Cost view',
    body: 'Per-app spend from Cost Explorer. Needs the cost-allocation tags activated, which takes AWS about 24 hours. On EKS the figures are estimates.',
    proof: ['simulated'],
  },
  {
    title: 'Evidence pack',
    body: 'A download that compares the policy Launchpad expects with what is actually attached to the role in your account, and lists any drift.',
    proof: ['real'],
  },
  {
    title: 'Organizations',
    body: 'Four roles, enforced on the server, with invitations by email. See the roles table below.',
    proof: ['simulated'],
  },
  {
    title: 'EKS on request',
    body: 'ECS Fargate is the default. An EKS Auto Mode cluster is available but switched off unless it is enabled on the deployment.',
    proof: ['real', 'beta'],
    proofNote: 'Provisioning and a build-and-deploy verified on real AWS. Off by default.',
  },
] as const;

export const ROLE_NAMES = ['Owner', 'Admin', 'Developer', 'Viewer'] as const;

type RoleRow = { capability: string; roles: readonly (typeof ROLE_NAMES)[number][] };

const ALL = ROLE_NAMES;
const OWNER_ADMIN_DEV = ['Owner', 'Admin', 'Developer'] as const;
const OWNER_ADMIN = ['Owner', 'Admin'] as const;
const OWNER = ['Owner'] as const;

// Mirrors deployment-services/shared/authz/org_matrix.py.
export const ROLE_ROWS: readonly RoleRow[] = [
  { capability: 'See infrastructures, apps and deploys', roles: ALL },
  { capability: 'Deploy and roll back', roles: OWNER_ADMIN_DEV },
  { capability: 'Read logs and metrics', roles: OWNER_ADMIN_DEV },
  { capability: 'Edit environment variables', roles: OWNER_ADMIN_DEV },
  { capability: 'Connect an AWS account', roles: OWNER_ADMIN },
  { capability: 'Databases, custom domains, costs', roles: OWNER_ADMIN },
  { capability: 'Delete an application', roles: OWNER_ADMIN },
  { capability: 'Invite and remove members, change roles', roles: OWNER_ADMIN },
  { capability: 'Infrastructure settings, evidence pack, provisioning logs', roles: OWNER },
  { capability: 'Exit export', roles: OWNER },
  { capability: 'Delete an infrastructure', roles: OWNER },
] as const;

export const FIT = {
  for: [
    'Teams that want their apps in their own AWS account with a push-to-deploy flow.',
    'Apps with a Dockerfile.',
    'Code on GitHub.',
  ],
  notYet: [
    'You need a SOC 2 or ISO attestation.',
    'You need SSO, SAML or SCIM.',
    'You deploy to more than one cloud.',
    'Your app has no Dockerfile and you rely on buildpacks.',
    'You need highly available managed databases.',
    'You need a status page or an SLA.',
  ],
} as const;

export const COMPARISON = {
  columns: ['Hosted PaaS', 'DIY Terraform and ECS', 'Launchpad'],
  rows: [
    {
      label: 'Where your app runs',
      cells: ['The vendor’s infrastructure', 'Your AWS account', 'Your AWS account'],
    },
    {
      label: 'Who pays AWS',
      cells: ['The vendor; you pay the vendor', 'You, directly', 'You, directly'],
    },
    {
      label: 'What the platform costs',
      cells: ['Set by the vendor', 'Your own time', 'Free during this period'],
    },
    {
      label: 'Who builds the pipeline',
      cells: ['The vendor', 'You', 'Launchpad'],
    },
    {
      label: 'What you keep if you stop',
      cells: [
        'What the vendor lets you export',
        'Everything; you built it',
        'Every resource in your account, plus an export with the Terraform that built it',
      ],
    },
  ],
} as const;

export const FAQ = [
  {
    q: 'Where do my secrets live?',
    a: 'Environment variables are encrypted with Fernet in Launchpad’s database and written into your task definitions at deploy time. Database credentials stay in your account: Secrets Manager (and Terraform state), referenced by ARN from the task definition. The GitHub token from sign-in has repo scope and is currently stored unencrypted in Launchpad’s database. That is a known gap.',
  },
  {
    q: 'What happens if Launchpad goes down?',
    a: 'Your apps keep running; they are ordinary ECS services in your account. Deploys, rollbacks and the dashboard stop until Launchpad is back.',
  },
  {
    q: 'Who pays AWS?',
    a: 'You do, directly. A NAT gateway and a load balancer are billed from the moment an infrastructure is provisioned, whether or not anything is deployed. An EKS control plane adds about $72 a month.',
  },
  {
    q: 'What do builds use?',
    a: 'Kaniko on Fargate in Launchpad’s AWS account. A build can run for up to 30 minutes; each infrastructure runs at most 2 builds at once, and each user can start 20 builds an hour. The source tarball sits in a Launchpad bucket and is deleted after the build.',
  },
  {
    q: 'Which regions?',
    a: 'The dashboard offers a fixed list of AWS regions. Real-AWS validation so far has been in us-east-1 only.',
  },
  {
    q: 'How do I remove Launchpad?',
    a: 'Delete the infrastructure from the dashboard first, so Launchpad can tear down what it built. Then run the uninstall script, or delete the role and policy by hand. The steps are in docs/IAM_POLICIES.md.',
  },
  {
    q: 'Is it free?',
    a: 'Launchpad is free during this period, with no tiers and no payment details. You still pay AWS directly for what runs in your account. If we ever introduce a charge, we will give notice before it begins.',
  },
] as const;
