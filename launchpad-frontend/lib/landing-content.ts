import { PROVIDER_ADAPTERS } from '@/lib/providers';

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
  keylessDoc: `${BLOB}/docs/KEYLESS_TRUST.md`,
  appUrlsDoc: `${BLOB}/docs/APP_URLS_AND_DOMAINS.md`,
  cliDoc: `${BLOB}/docs/CLI.md`,
  mcpDoc: `${BLOB}/docs/MCP.md`,
  securityPolicy: `${BLOB}/SECURITY.md`,
  newIssue: `${REPO_URL}/issues/new`,
} as const;

function join(items: string[], word: 'or' | 'and'): string {
  return items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} ${word} ${items[items.length - 1]}`;
}

const GA = PROVIDER_ADAPTERS.filter((a) => a.status === 'ga');
const BETA = PROVIDER_ADAPTERS.filter((a) => a.status === 'beta');
// The GA clouds that bill the customer for what Launchpad creates; a cluster the customer brings has no such bill.
const GA_BILLING = GA.filter((a) => Object.values(a.compute).some((c) => c.costs !== 'estimate'));

export const GA_ACCOUNT_NOUNS = join(GA_BILLING.map((a) => a.accountNoun), 'or');
export const GA_LABELS = join(GA_BILLING.map((a) => a.label), 'or');
export const BETA_LABELS = join(BETA.map((a) => a.label), 'and');
export const BETA_VERB = BETA.length === 1 ? 'is' : 'are';

export type Feature = {
  title: string;
  body: string;
  beta?: boolean;
};

const LAUNCHPAD_ORIGIN = process.env.NEXT_PUBLIC_API_GATEWAY_URL || 'https://<launchpad-host>';
const CALLBACK_URL = `${LAUNCHPAD_ORIGIN}/api/infrastructures/onboarding/callback`;

export const ONBOARDING_COMMAND = [
  'export LAUNCHPAD_INFRA_ID=<infra-id>',
  `export LAUNCHPAD_CALLBACK_URL=${CALLBACK_URL}`,
  'export LAUNCHPAD_ONBOARDING_TOKEN=<one-time-token>',
  'export LAUNCHPAD_EXPECTED_ACCOUNT_ID=<your-aws-account-id>',
  'export LAUNCHPAD_COMPUTE_TYPE=ecs_fargate',
  'export LAUNCHPAD_TRUST_MODE=web_identity',
  `export LAUNCHPAD_OIDC_ISSUER=${LAUNCHPAD_ORIGIN}`,
  'curl -fsSL https://raw.githubusercontent.com/MohamedAklamaash/launchpad/<pinned-ref>/app_scripts/create_aws_role.sh | bash',
].join('\n');

export const STEPS = [
  {
    title: 'Connect an account',
    body: 'Paste one command into your cloud shell. It creates a role that trusts Launchpad through 5-minute tokens, no stored keys, and calls back when it is done. You can delete the role at any time.',
    eta: 'About 2 minutes',
  },
  {
    title: 'Provision',
    body: 'Terraform creates the network, load balancer, cluster, image builder and HTTPS URL inside your account. The Beta clouds are real-capable but not yet verified on a real account.',
    eta: 'Usually 5 to 10 minutes',
  },
  {
    title: 'Push to deploy',
    body: 'Pick a repository and a branch. Every push builds the Dockerfile in your account, pushes the image to your registry and rolls it out behind the URL.',
    eta: 'A first build is 3 to 6 minutes',
  },
] as const;

/** The three doors under the hero: what you do, what you get, where to read more. */
export const DOORS = [
  {
    title: 'Connect',
    body: 'One script, one role in your account. Nothing is created until you run it, and the role is yours to delete.',
    href: '/security',
    link: 'What the role can do',
  },
  {
    title: 'Deploy',
    body: 'Push to GitHub. The image builds in your account and goes live behind an HTTPS URL, with rollback to any earlier release.',
    href: '/docs/quickstart',
    link: 'Quickstart',
  },
  {
    title: 'Operate',
    body: 'Live build and app logs, CPU, memory and request graphs, managed PostgreSQL, MySQL, Redis and DocumentDB, four roles for your team.',
    href: '/docs/concepts',
    link: 'How it is put together',
  },
] as const;

/** What the customer pays, line by line, with the trigger for each charge. Launchpad itself is free. */
export const COST_LINES = [
  { item: 'Launchpad', when: 'Always', cost: '$0', note: 'No plans, no card. We give notice before any charge is introduced.' },
  { item: 'NAT gateway and load balancer', when: 'From the moment an infrastructure is provisioned', cost: 'about $2.60 a day', note: 'Billed by AWS whether or not anything is deployed. Deleting the infrastructure stops it.' },
  { item: 'Containers', when: 'While an app runs', cost: 'per vCPU and GB hour', note: 'Fargate tasks at the size you pick; scale an app to zero and it stops billing.' },
  { item: 'Builds', when: 'Per deploy', cost: 'per build minute', note: 'CodeBuild in your account. Each infrastructure runs at most 2 builds at once.' },
  { item: 'EKS control plane', when: 'If you choose Kubernetes', cost: 'about $72 a month', note: 'Plus the nodes your apps need.' },
  { item: 'Managed databases', when: 'If you add them', cost: 'per instance hour', note: 'RDS, ElastiCache or DocumentDB at the class you pick. Single-AZ.' },
  { item: 'Logs, images, CloudFront traffic', when: 'As used', cost: 'metered', note: 'Build logs expire after 30 days; the last 10 images per app are kept.' },
] as const;

export type Benefit = { title: string; body: string; orgsOnly?: boolean };

export const BENEFITS: readonly Benefit[] = [
  {
    title: 'Your cloud, your data',
    body: 'Apps, builds, images, URLs, databases and logs live in your account, on your cloud bill. Launchpad runs the dashboard, not your apps; if it goes down, they keep running.',
  },
  {
    title: 'Git push to deploy',
    body: 'Push a branch. Launchpad builds your Dockerfile and rolls it out.',
  },
  {
    title: 'Logs, rollback, databases built in',
    body: 'Live build and app logs, rollback with a preview, managed Postgres, MySQL, Redis and DocumentDB.',
  },
  {
    title: 'Team roles',
    body: 'Owner, admin, developer and viewer, enforced on the server. Invite by email.',
    orgsOnly: true,
  },
] as const;

export const FEATURES: readonly Feature[] = [
  {
    title: 'Push to deploy',
    body: 'Pick a repository and a branch. Every push arrives through a GitHub webhook signed with that app’s own secret, and Launchpad ships it.',
  },
  {
    title: 'Builds in your account',
    body: 'Each infrastructure gets its own CodeBuild project in your AWS account, which builds your Dockerfile and pushes to your registry. Private repositories and monorepo build contexts work.',
  },
  {
    title: 'Live build logs',
    body: 'Follow a build line by line while it runs.',
  },
  {
    title: 'Runtime logs and metrics',
    body: 'Read a running app’s logs and CPU, memory, request and latency graphs without opening the AWS console.',
    beta: true,
  },
  {
    title: 'Rollback with a preview',
    body: 'Redeploy an earlier release from the history. The preview shows what will change before you confirm.',
  },
  {
    title: 'Managed databases',
    body: 'PostgreSQL 15–17, MySQL 8.0 and 8.4, Redis 7.1, DocumentDB 5.0, in private subnets with credentials in your Secrets Manager. Single-AZ: no high availability, no backup policy. RDS and DocumentDB are encrypted at rest and take a final snapshot on delete; Redis uses TLS in transit and has neither.',
  },
  {
    title: 'Environment variables',
    body: 'Set per app in the dashboard, encrypted at rest with Fernet in Launchpad’s database, applied on the next deploy.',
  },
  {
    title: 'HTTPS URLs and custom domains',
    body: 'Every app on ECS Fargate gets an HTTPS CloudFront URL in your account. Custom domains get an ACM certificate and their own distribution there too, with the DNS records written to your Route53 zone or shown for you to add.',
    beta: true,
  },
  {
    title: 'Cost view',
    body: 'Per-app spend from Cost Explorer. Needs the cost-allocation tags activated, which takes AWS about 24 hours. On EKS the figures are estimates.',
  },
  {
    title: 'Evidence pack',
    body: 'A download that compares the policy Launchpad expects with what is actually attached to the role in your account, and lists any drift.',
  },
  {
    title: 'Organizations',
    body: 'Four roles, enforced on the server, with invitations by email. See the roles table below.',
  },
  {
    title: 'EKS on request',
    body: 'ECS Fargate is the default. An EKS Auto Mode cluster is available on request.',
  },
] as const;

export const ROLE_NAMES = ['Owner', 'Admin', 'Developer', 'Viewer'] as const;

type RoleRow = { capability: string; roles: readonly (typeof ROLE_NAMES)[number][] };

const ALL = ROLE_NAMES;
const OWNER_ADMIN_DEV = ['Owner', 'Admin', 'Developer'] as const;
const OWNER_ADMIN = ['Owner', 'Admin'] as const;
const OWNER = ['Owner'] as const;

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
    'Teams that want their apps in their own cloud account with a push-to-deploy flow.',
    'Apps with a Dockerfile.',
    'Code on GitHub.',
  ],
  notYet: [
    'You need a SOC 2 or ISO attestation.',
    'You need SSO, SAML or SCIM.',
    'You need Google Cloud or Azure proven in production: both are in Beta, live and real-capable but not yet verified on a real account.',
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
      cells: ['The vendor’s infrastructure', 'Your cloud account', 'Your cloud account'],
    },
    {
      label: 'Who pays the cloud bill',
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
    a: 'Environment variables are encrypted with Fernet in Launchpad’s database and written into your task definitions at deploy time. Database credentials stay in your account: Secrets Manager (and Terraform state), referenced by ARN from the task definition. The GitHub token from sign-in has repo scope and is encrypted at rest with AES-256-GCM in Launchpad’s database.',
  },
  {
    q: 'What happens if Launchpad goes down?',
    a: 'Your apps keep running; on AWS they are ordinary ECS services in your account. Deploys, rollbacks and the dashboard stop until Launchpad is back.',
  },
  {
    q: 'Who pays the cloud bill?',
    a: 'You do, directly. On AWS, a NAT gateway and a load balancer are billed from the moment an infrastructure is provisioned, whether or not anything is deployed, and an EKS control plane adds about $72 a month. After that you pay for your containers, build minutes, image storage, CloudFront traffic, logs and any databases you add.',
  },
  {
    q: 'Where do builds run?',
    a: 'In a CodeBuild project in your own AWS account, billed per build minute on your AWS bill. Launchpad downloads the commit from GitHub, puts it in a private bucket in your account (deleted after the build) and starts the build. A build can run for up to 30 minutes; each infrastructure runs at most 2 builds at once, and each user can start 20 builds an hour.',
  },
  {
    q: 'Which regions?',
    a: 'Pick one of the regions the dashboard lists for your cloud when you connect an account.',
  },
  {
    q: 'How do I remove Launchpad?',
    a: 'To keep what runs, download the exit export and use Complete exit: Launchpad stops deploying and your resources stay. To remove everything, delete the infrastructure from the dashboard so Launchpad tears down what it built. Either way, finish by running the uninstall script, or delete the role and policy by hand. The steps are in docs/IAM_POLICIES.md.',
  },
  {
    q: 'Is it free?',
    a: 'Launchpad is free during this period, with no tiers and no payment details. You still pay your cloud provider directly for what runs in your account. If we ever introduce a charge, we will give notice before it begins.',
  },
] as const;
