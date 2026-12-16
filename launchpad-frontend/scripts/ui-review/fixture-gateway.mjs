import http from 'node:http';
import { createHash, randomUUID } from 'node:crypto';
import { USER, ORG_TEAM_ID, ORG_PERSONAL_ID, decodeJwt, forgeTokens } from './make-token.mjs';

const PORT = Number(process.env.PORT || 18080);
const BOOT = Date.now();
const MIN = 60_000;
const HOUR = 60 * MIN;
const DAY = 24 * HOUR;
const iso = (ms) => new Date(ms).toISOString();
const ago = (ms) => iso(BOOT - ms);

const POLICY_VERSION = 9;
const PLATFORM_ACCOUNT_ID = '210987654321';
const PLATFORM_USER = 'launchpad-platform';
const PLATFORM_ZONE = 'launchpad.aklamaash.me';

function hex(seed, len = 40) {
  let out = '';
  for (let i = 0; out.length < len; i++) out += createHash('sha1').update(`${seed}:${i}`).digest('hex');
  return out.slice(0, len);
}

function noise(seed, i) {
  const h = createHash('sha1').update(`${seed}:${i}`).digest();
  return h.readUInt32BE(0) / 0xffffffff;
}

export const IDS = {
  infra: {
    prod: '0193a4c3-1a00-7c11-8e21-6b4d2f9a0001',
    eks: '0193a4c3-1a00-7c11-8e21-6b4d2f9a0002',
    gcp: '0193a4c3-1a00-7c11-8e21-6b4d2f9a0003',
    azure: '0193a4c3-1a00-7c11-8e21-6b4d2f9a0004',
    pending: '0193a4c3-1a00-7c11-8e21-6b4d2f9a0005',
    byo: '0193a4c3-1a00-7c11-8e21-6b4d2f9a0006',
  },
  env: {
    prod: '0193a4c3-2b00-7d22-9f32-7c5e3a0b0001',
    eks: '0193a4c3-2b00-7d22-9f32-7c5e3a0b0002',
    gcp: '0193a4c3-2b00-7d22-9f32-7c5e3a0b0003',
    azure: '0193a4c3-2b00-7d22-9f32-7c5e3a0b0004',
    pending: '0193a4c3-2b00-7d22-9f32-7c5e3a0b0005',
    byo: '0193a4c3-2b00-7d22-9f32-7c5e3a0b0006',
  },
  app: {
    fleet: '0193a4c4-3c00-7e33-a043-8d6f4b1c0001',
    telemetry: '0193a4c4-3c00-7e33-a043-8d6f4b1c0002',
    dashboard: '0193a4c4-3c00-7e33-a043-8d6f4b1c0003',
    route: '0193a4c4-3c00-7e33-a043-8d6f4b1c0004',
    firmware: '0193a4c4-3c00-7e33-a043-8d6f4b1c0005',
    sim: '0193a4c4-3c00-7e33-a043-8d6f4b1c0006',
  },
  db: {
    postgres: '0193a4c5-4d00-7f44-b154-9e7a5c2d0001',
    redis: '0193a4c5-4d00-7f44-b154-9e7a5c2d0002',
  },
  domain: {
    verified: '0193a4c6-5e00-7055-c265-af8b6d3e0001',
    pending: '0193a4c6-5e00-7055-c265-af8b6d3e0002',
  },
};

const MEMBERS = [
  { id: 'mbr-0001', account_id: USER.accountId, user_id: USER.id, display_name: USER.userName, email: USER.email, role: 'owner', joined_at: ago(212 * DAY) },
  { id: 'mbr-0002', account_id: '0193a4c2-7d10-7b3e-9a41-2f6c8e1d5a12', user_id: '0193a4c2-7d10-7b3e-9a41-2f6c8e1d5a11', display_name: 'Daniel Okafor', email: 'daniel@acme-robotics.example', role: 'admin', joined_at: ago(180 * DAY) },
  { id: 'mbr-0003', account_id: '0193a4c2-7d10-7b3e-9a41-2f6c8e1d5a22', user_id: '0193a4c2-7d10-7b3e-9a41-2f6c8e1d5a21', display_name: 'Priya Raman', email: 'priya@acme-robotics.example', role: 'developer', joined_at: ago(96 * DAY) },
  { id: 'mbr-0004', account_id: '0193a4c2-7d10-7b3e-9a41-2f6c8e1d5a32', user_id: '0193a4c2-7d10-7b3e-9a41-2f6c8e1d5a31', display_name: 'Tom Becker', email: 'tom@acme-robotics.example', role: 'viewer', joined_at: ago(21 * DAY) },
];

const ORGS = [
  { id: ORG_TEAM_ID, name: 'Acme Robotics', role: 'owner', is_personal: false },
  { id: ORG_PERSONAL_ID, name: 'Maya Chen', role: 'owner', is_personal: true },
];

const INVITATIONS = [
  { id: '0193a4c7-6f00-7166-d376-b09c7e4f0001', email: 'lena.fischer@acme-robotics.example', role: 'developer', invited_by_account_id: USER.accountId, expires_at: iso(BOOT + 5 * DAY), created_at: ago(2 * DAY) },
];

const CURRENT_USER = {
  id: USER.id,
  email: USER.email,
  user_name: USER.userName,
  role: USER.role,
  roles: {},
  profile_url: 'https://avatars.githubusercontent.com/u/9919?v=4',
  infra_id: Object.values(IDS.infra),
  metadata: {
    github: { id: '58132947', username: 'mayachen-acme', profile_url: 'https://avatars.githubusercontent.com/u/9919?v=4', email: USER.email },
  },
  created_at: ago(212 * DAY),
  updated_at: ago(3 * DAY),
};

const INVITED_USERS = MEMBERS.slice(1).map((m) => ({
  id: m.user_id,
  email: m.email,
  user_name: m.display_name,
  role: m.role === 'admin' ? 'admin' : m.role === 'developer' ? 'user' : 'guest',
  infra_id: [IDS.infra.prod, IDS.infra.gcp],
  invited_by: USER.id,
  is_authenticated: true,
  created_at: m.joined_at,
}));

const INFRA_INVITED = INVITED_USERS.slice(0, 3).map(({ id, email, user_name, role }) => ({ id, email, user_name, role }));

function infra(o) {
  const aws = o.provider === 'aws';
  return {
    id: o.id,
    name: o.name,
    cloud_provider: o.provider,
    region: o.region,
    provider_identity: o.identity,
    provider_status: aws ? 'ga' : 'preview',
    max_cpu: o.maxCpu,
    max_memory: o.maxMemory / 1024,
    code: o.code,
    compute_type: o.compute,
    owner_id: USER.id,
    user_id: USER.id,
    status: o.status,
    is_cloud_authenticated: o.authenticated,
    is_mock: false,
    policy_version: aws ? o.policyVersion ?? null : null,
    current_policy_version: aws ? POLICY_VERSION : null,
    required_policy_version: aws ? POLICY_VERSION : null,
    policy_refresh_required: aws && o.policyVersion != null && o.policyVersion < POLICY_VERSION,
    invited_users: o.invited ?? [],
    onboarding_method: o.onboarding ?? 'script',
    cfn_stack_name: o.cfnStack ?? null,
    platform_account_id: PLATFORM_ACCOUNT_ID,
    platform_user: PLATFORM_USER,
    metadata: aws ? { aws_region: o.region } : {},
    exited_at: null,
    created_at: o.createdAt,
    updated_at: o.updatedAt,
    environment: { id: o.envId, infrastructure_id: o.id, status: o.status, ...(o.environment ?? {}) },
  };
}

const INFRAS = [
  infra({
    id: IDS.infra.prod, envId: IDS.env.prod, name: 'production', provider: 'aws', region: 'us-east-1', compute: 'ecs_fargate',
    code: '482910376512', identity: { account_id: '482910376512' }, status: 'ACTIVE', authenticated: true, policyVersion: 9,
    maxCpu: 16, maxMemory: 32768, invited: INFRA_INVITED, onboarding: 'cloudformation', cfnStack: 'LaunchpadOnboarding-0193a4c3',
    createdAt: ago(190 * DAY), updatedAt: ago(4 * HOUR),
    environment: {
      vpc_id: 'vpc-0a7f3c91d2e4b5861',
      ecs_cluster_arn: 'arn:aws:ecs:us-east-1:482910376512:cluster/launchpad-production',
      alb_arn: 'arn:aws:elasticloadbalancing:us-east-1:482910376512:loadbalancer/app/launchpad-production/7c2e91f0a3b4d5e6',
      alb_dns: 'launchpad-production-1284519730.us-east-1.elb.amazonaws.com',
      ecr_repository_url: '482910376512.dkr.ecr.us-east-1.amazonaws.com/launchpad-production',
      task_execution_role_arn: 'arn:aws:iam::482910376512:role/launchpad-production-task-exec',
      subnet_ids: ['subnet-0b91c2d3e4f5a6071', 'subnet-0c82d3e4f5a6b7182'],
      security_group_ids: ['sg-0d73e4f5a6b7c8293'],
    },
  }),
  infra({
    id: IDS.infra.eks, envId: IDS.env.eks, name: 'robotics-eu', provider: 'aws', region: 'eu-west-1', compute: 'eks',
    code: '731205948263', identity: { account_id: '731205948263' }, status: 'PROVISIONING', authenticated: true, policyVersion: 8,
    maxCpu: 32, maxMemory: 65536, createdAt: ago(38 * MIN), updatedAt: ago(2 * MIN),
  }),
  infra({
    id: IDS.infra.gcp, envId: IDS.env.gcp, name: 'ml-research', provider: 'gcp', region: 'us-central1', compute: 'cloud_run',
    code: 'acme-robotics-ml', identity: { project_id: 'acme-robotics-ml', service_account_email: 'launchpad-deployer@acme-robotics-ml.iam.gserviceaccount.com' },
    status: 'ACTIVE', authenticated: true, maxCpu: 8, maxMemory: 16384, createdAt: ago(64 * DAY), updatedAt: ago(26 * HOUR),
    environment: { alb_dns: 'launchpad-ml-research-uc.a.run.app' },
  }),
  infra({
    id: IDS.infra.azure, envId: IDS.env.azure, name: 'eu-staging', provider: 'azure', region: 'westeurope', compute: 'container_apps',
    code: '5f2c8a91-3e47-4b6d-9a12-7c0e4d8b3f65',
    identity: { tenant_id: 'b7e1c4a2-9d36-4f58-8a20-1e6f3c9d7b04', subscription_id: '5f2c8a91-3e47-4b6d-9a12-7c0e4d8b3f65', client_id: 'e3a9d7c1-5b24-4c86-a1f0-8d2b6e4c9a17' },
    status: 'ERROR', authenticated: true, maxCpu: 4, maxMemory: 8192, createdAt: ago(3 * DAY), updatedAt: ago(3 * DAY - 22 * MIN),
  }),
  infra({
    id: IDS.infra.pending, envId: IDS.env.pending, name: 'warehouse-edge', provider: 'aws', region: 'us-west-2', compute: 'ecs_fargate',
    code: '903817264550', identity: null, status: 'PENDING', authenticated: false, maxCpu: 4, maxMemory: 8192,
    createdAt: ago(12 * MIN), updatedAt: ago(12 * MIN),
  }),
  infra({
    id: IDS.infra.byo, envId: IDS.env.byo, name: 'factory-floor', provider: 'byo', region: null, compute: 'byo_k8s',
    code: 'factory-k3s',
    identity: {
      server: 'https://k8s.factory.acme-robotics.example:6443', namespace: 'launchpad', service_account: 'launchpad-deployer',
      ingress_class: 'traefik', ingress_namespace: 'traefik', cluster_uid: '5b0c6e1a-6d4e-4b8f-9a0e-1f2e3d4c5b6a',
      registry: 'ghcr.io/acme-robotics/launchpad',
    },
    status: 'ACTIVE', authenticated: true, maxCpu: 8, maxMemory: 16384, createdAt: ago(9 * DAY), updatedAt: ago(2 * HOUR),
    environment: { cluster_arn: 'https://k8s.factory.acme-robotics.example:6443', ecr_repository_url: 'ghcr.io/acme-robotics/launchpad' },
  }),
];

const AZURE_ERROR =
  "Terraform apply failed in module.container_apps: creating Managed Environment \"lp-eu-staging-env\" (Resource Group \"launchpad-eu-staging\"): " +
  "unexpected status 409 (409 Conflict) with error: MaxNumberOfRegionalEnvironmentsInSubExceeded: The subscription '5f2c8a91-3e47-4b6d-9a12-7c0e4d8b3f65' " +
  "cannot have more than 1 environments in West Europe. Delete an unused environment or request a quota increase, then reprovision.";

function app(o) {
  const inf = INFRAS.find((i) => i.id === o.infra);
  const repo = `https://github.com/acme-robotics/${o.name}`;
  const label = `${o.name}-${hex(o.id, 6)}`;
  const isAws = inf.cloud_provider === 'aws';
  const live = o.live !== false;
  const deploymentUrl = !live ? null : isAws ? `http://${inf.environment.alb_dns}/${o.name}` : `https://${o.name}-${hex(o.id, 10)}-uc.a.run.app`;
  return {
    id: o.id,
    name: o.name,
    description: o.description,
    infrastructure_id: o.infra,
    status: o.status,
    is_sleeping: o.status === 'SLEEPING',
    auto_deploy_paused: o.autoDeployPaused ?? false,
    webhook_configured: o.webhook ?? true,
    last_webhook_at: o.webhook === false ? null : o.lastWebhookAt ?? o.updatedAt,
    last_webhook_result: o.webhook === false ? null : o.lastWebhookResult ?? 'deployed',
    cpu: o.cpu / 1024,
    memory: o.memory / 1024,
    storage: 20,
    port: o.port,
    url: repo,
    branch: o.branch,
    dockerfile_path: o.dockerfile ?? 'Dockerfile',
    build_context: o.buildContext ?? null,
    envs: o.envs,
    attached_database_ids: o.dbs ?? [],
    deployment_url: deploymentUrl,
    host_url: live && isAws ? `https://${label}.${PLATFORM_ZONE}` : null,
    host_url_status: live && isAws ? 'ACTIVE' : null,
    infrastructure_exited: false,
    build_id: o.status === 'BUILDING' ? `lp-build-${hex(o.id + 'build', 12)}` : null,
    error_message: o.error ?? null,
    created_at: o.createdAt,
    updated_at: o.updatedAt,
  };
}

const APPS = [
  app({
    id: IDS.app.fleet, infra: IDS.infra.prod, name: 'fleet-api', status: 'ACTIVE', branch: 'main', port: 8080, cpu: 1024, memory: 2048,
    description: 'REST + gRPC API for robot fleet registration, heartbeats and job dispatch.',
    envs: { NODE_ENV: 'production', LOG_LEVEL: 'info', DATABASE_URL: 'postgres://fleet:********@fleet-db.cluster-c8x1.us-east-1.rds.amazonaws.com:5432/fleet', REDIS_URL: 'redis://fleet-cache.x7k2.use1.cache.amazonaws.com:6379', JWT_ISSUER: 'https://auth.acme-robotics.example' },
    dbs: [IDS.db.postgres, IDS.db.redis], createdAt: ago(185 * DAY), updatedAt: ago(4 * HOUR), lastWebhookAt: ago(4 * HOUR + 3 * MIN),
  }),
  app({
    id: IDS.app.telemetry, infra: IDS.infra.prod, name: 'telemetry-ingest', status: 'DEPLOYING', branch: 'main', port: 9000, cpu: 2048, memory: 4096,
    description: 'Ingests MQTT telemetry from robots and writes to the time-series store.',
    dockerfile: 'deploy/Dockerfile', buildContext: '.',
    envs: { RUST_LOG: 'telemetry_ingest=info', MQTT_BROKER: 'mqtts://broker.acme-robotics.example:8883', BATCH_SIZE: '500' },
    dbs: [IDS.db.postgres], createdAt: ago(140 * DAY), updatedAt: ago(90 * 1000), lastWebhookAt: ago(5 * MIN),
  }),
  app({
    id: IDS.app.dashboard, infra: IDS.infra.prod, name: 'operator-dashboard', status: 'SLEEPING', branch: 'release/2.4', port: 3000, cpu: 512, memory: 1024,
    description: 'Internal Next.js dashboard for floor operators.',
    envs: { NEXT_PUBLIC_API_URL: 'https://api.acme-robotics.example', NODE_ENV: 'production' },
    createdAt: ago(120 * DAY), updatedAt: ago(14 * HOUR), lastWebhookAt: ago(3 * DAY), lastWebhookResult: 'ignored', autoDeployPaused: true,
  }),
  app({
    id: IDS.app.route, infra: IDS.infra.gcp, name: 'route-planner', status: 'BUILDING', branch: 'feat/multi-agent-paths', port: 8000, cpu: 2048, memory: 4096,
    description: 'Multi-agent path planning service (Python, OR-Tools).',
    envs: { PYTHONUNBUFFERED: '1', SOLVER_TIMEOUT_MS: '1500', WORKERS: '4' },
    createdAt: ago(41 * DAY), updatedAt: ago(40 * 1000), lastWebhookAt: ago(70 * 1000),
  }),
  app({
    id: IDS.app.firmware, infra: IDS.infra.gcp, name: 'firmware-registry', status: 'FAILED', branch: 'main', port: 8080, cpu: 512, memory: 1024,
    description: 'Signed firmware artifact registry for OTA updates.',
    envs: { GCS_BUCKET: 'acme-firmware-artifacts', SIGNING_KEY_ID: 'projects/acme-robotics-ml/locations/global/keyRings/ota/cryptoKeys/fw' },
    error: 'Deployment failed: container exited with code 1 before passing the health check on port 8080 (ModuleNotFoundError: No module named \'cryptography.hazmat.bindings._rust\'). Check the build logs for the failing layer.',
    live: false, webhook: false, createdAt: ago(9 * DAY), updatedAt: ago(2 * HOUR),
  }),
  app({
    id: IDS.app.sim, infra: IDS.infra.gcp, name: 'sim-runner', status: 'ACTIVE', branch: 'main', port: 8080, cpu: 4096, memory: 8192,
    description: 'Runs nightly simulation batches against new navigation builds.',
    envs: { SIM_SCENARIOS: 'warehouse-a,warehouse-b,loading-dock', MAX_PARALLEL: '6' },
    createdAt: ago(33 * DAY), updatedAt: ago(19 * HOUR), lastWebhookAt: ago(19 * HOUR + 4 * MIN),
  }),
];

const COMMITS = {
  fleet: ['Add idempotency keys to job dispatch', 'Bump grpc-js to 1.12.4', 'Fix heartbeat timeout off-by-one', 'Paginate /robots by cursor', 'Initial fleet registry'],
  telemetry: ['Batch writes by robot shard', 'Drop malformed IMU frames instead of panicking', 'Switch to rustls', 'Add Prometheus exporter'],
  dashboard: ['Dark mode for floor screens', 'Show battery trends per bay', 'Upgrade to Next 15'],
  route: ['Prototype CBS solver', 'Cache warehouse graphs', 'Expose /plan/batch'],
  firmware: ['Move signing to Cloud KMS', 'Pin cryptography wheel', 'Add SBOM upload'],
  sim: ['Add loading-dock scenario', 'Parallelize scenario runs', 'Record rosbag artifacts to GCS'],
};

function deploymentsFor(key, a, plan) {
  const inf = INFRAS.find((i) => i.id === a.infrastructure_id);
  return plan.map(([status, hoursAgo, triggeredBy = 'DEPLOY'], idx) => {
    const sha = hex(`${a.id}:${idx}`);
    return {
      id: `${a.id.slice(0, 24)}${hex(a.id + idx, 12)}`,
      image_tag: `${a.name}-${sha.slice(0, 12)}`,
      commit_sha: sha,
      commit_message: COMMITS[key][idx % COMMITS[key].length],
      compute_type: inf.compute_type,
      status,
      triggered_by: triggeredBy,
      created_at: ago(hoursAgo * HOUR),
      rollback_addressable: status === 'SUCCEEDED' && idx > 0,
      has_build_logs: true,
    };
  });
}

const DEPLOYMENTS = {
  [IDS.app.fleet]: deploymentsFor('fleet', APPS[0], [['SUCCEEDED', 4], ['SUCCEEDED', 29], ['FAILED', 30], ['SUCCEEDED', 74, 'ROLLBACK'], ['SUCCEEDED', 170], ['SUCCEEDED', 4400]]),
  [IDS.app.telemetry]: deploymentsFor('telemetry', APPS[1], [['SUCCEEDED', 52], ['SUCCEEDED', 120], ['FAILED', 121], ['SUCCEEDED', 300]]),
  [IDS.app.dashboard]: deploymentsFor('dashboard', APPS[2], [['SUCCEEDED', 80], ['SUCCEEDED', 200], ['SUCCEEDED', 610]]),
  [IDS.app.route]: deploymentsFor('route', APPS[3], [['SUCCEEDED', 20], ['FAILED', 22], ['SUCCEEDED', 96]]),
  [IDS.app.firmware]: deploymentsFor('firmware', APPS[4], [['FAILED', 2], ['FAILED', 3], ['SUCCEEDED', 140]]),
  [IDS.app.sim]: deploymentsFor('sim', APPS[5], [['SUCCEEDED', 19], ['SUCCEEDED', 66], ['SUCCEEDED', 210], ['FAILED', 211]]),
};

const DATABASES = [
  {
    id: IDS.db.postgres, environment_id: IDS.env.prod, name: 'fleet-db', engine: 'postgres', engine_version: '16', instance_class: 'db.t3.medium',
    allocated_storage: 100, status: 'ACTIVE', host: 'fleet-db.cluster-c8x1kq2m7z.us-east-1.rds.amazonaws.com', port: 5432,
    secret_arn: 'arn:aws:secretsmanager:us-east-1:482910376512:secret:launchpad/fleet-db-Xk29Qa', error_message: null,
    created_at: ago(150 * DAY), updated_at: ago(150 * DAY - 14 * MIN),
  },
  {
    id: IDS.db.redis, environment_id: IDS.env.prod, name: 'fleet-cache', engine: 'redis', engine_version: '7.1', instance_class: 'cache.t3.small',
    allocated_storage: null, status: 'PROVISIONING', host: null, port: null, secret_arn: null, error_message: null,
    created_at: ago(6 * MIN), updated_at: ago(1 * MIN),
  },
];

const fleetLabel = new URL(APPS[0].host_url).hostname;
const CUSTOM_DOMAINS = [
  {
    id: IDS.domain.verified, application_id: IDS.app.fleet, hostname: 'api.acme-robotics.example', status: 'VALIDATED',
    expires_at: iso(BOOT + 320 * DAY), last_verified_at: ago(6 * HOUR), created_at: ago(60 * DAY),
    routing_mode: 'cdn', dns_mode: 'zone',
    ownership_txt: { name: '_launchpad-challenge.api.acme-robotics.example', type: 'TXT', value: `lp-verify=${hex('own-api', 32)}`, written: true },
    routing_record: { name: 'api.acme-robotics.example', type: 'CNAME', value: `${hex('cdn-api', 14)}.cloudfront.net`, written: true },
    cname_to_edge: { name: 'api.acme-robotics.example', type: 'CNAME', value: fleetLabel },
    acm_validation: { name: `_${hex('acm-api', 32)}.api.acme-robotics.example`, type: 'CNAME', value: `_${hex('acm-api-v', 32)}.mhbtsbpdnt.acm-validations.aws.` },
  },
  {
    id: IDS.domain.pending, application_id: IDS.app.fleet, hostname: 'fleet.acme-robotics.example', status: 'PENDING',
    expires_at: iso(BOOT + 6 * DAY), last_verified_at: null, created_at: ago(20 * MIN),
    routing_mode: 'cdn', dns_mode: 'manual',
    ownership_txt: { name: '_launchpad-challenge.fleet.acme-robotics.example', type: 'TXT', value: `lp-verify=${hex('own-fleet', 32)}`, written: false },
    routing_record: { name: 'fleet.acme-robotics.example', type: 'CNAME', value: null, written: false },
    cname_to_edge: { name: 'fleet.acme-robotics.example', type: 'CNAME', value: fleetLabel },
    acm_validation: null,
  },
];

const AWS_REGIONS = [
  ['us-east-1', 'US East (N. Virginia)'], ['us-east-2', 'US East (Ohio)'], ['us-west-2', 'US West (Oregon)'],
  ['eu-west-1', 'Europe (Ireland)'], ['eu-central-1', 'Europe (Frankfurt)'], ['ap-south-1', 'Asia Pacific (Mumbai)'],
  ['ap-southeast-1', 'Asia Pacific (Singapore)'], ['ap-northeast-1', 'Asia Pacific (Tokyo)'],
].map(([value, label]) => ({ value, label }));

const CAPABILITIES = {
  compute_types: [
    { value: 'ecs_fargate', label: 'ECS Fargate', enabled: true },
    { value: 'eks', label: 'EKS', enabled: true },
  ],
  providers: [
    {
      id: 'aws', label: 'AWS', status: 'ga', available: true, regions: AWS_REGIONS,
      compute: [{ id: 'ecs_fargate', label: 'ECS Fargate', kind: 'containers', enabled: true }, { id: 'eks', label: 'EKS', kind: 'kubernetes', enabled: true }],
      databases: [
        { engine: 'postgres', label: 'PostgreSQL', versions: ['17', '16', '15'], instance_classes: ['db.t3.micro', 'db.t3.small', 'db.t3.medium', 'db.r6g.large'] },
        { engine: 'mysql', label: 'MySQL', versions: ['8.4', '8.0'], instance_classes: ['db.t3.micro', 'db.t3.small', 'db.t3.medium', 'db.r6g.large'] },
        { engine: 'redis', label: 'Redis', versions: ['7.1'], instance_classes: ['cache.t3.micro', 'cache.t3.small', 'cache.t3.medium', 'cache.r6g.large'] },
        { engine: 'docdb', label: 'MongoDB (DocumentDB)', versions: ['5.0.0'], instance_classes: ['db.t3.medium', 'db.r6g.large'] },
      ],
      onboarding: { script: 'create_aws_role.sh', shell: 'bash' },
    },
    {
      id: 'gcp', label: 'Google Cloud', status: 'preview', available: true,
      regions: [['us-central1', 'Iowa (us-central1)'], ['us-east1', 'South Carolina (us-east1)'], ['europe-west1', 'Belgium (europe-west1)'], ['asia-south1', 'Mumbai (asia-south1)']].map(([value, label]) => ({ value, label })),
      compute: [{ id: 'cloud_run', label: 'Cloud Run', kind: 'containers', enabled: true }, { id: 'gke_autopilot', label: 'GKE Autopilot', kind: 'kubernetes', enabled: true }],
      databases: [
        { engine: 'postgres', label: 'Cloud SQL for PostgreSQL', versions: ['16', '15'], instance_classes: ['db-f1-micro', 'db-g1-small', 'db-custom-1-3840'] },
        { engine: 'redis', label: 'Memorystore for Redis', versions: ['7.2'], instance_classes: ['BASIC_M1', 'STANDARD_M1'] },
      ],
      onboarding: { script: 'create_gcp_service_account.sh', shell: 'bash' },
    },
    {
      id: 'azure', label: 'Azure', status: 'preview', available: true,
      regions: [['eastus', 'East US'], ['westeurope', 'West Europe'], ['northeurope', 'North Europe'], ['centralindia', 'Central India']].map(([value, label]) => ({ value, label })),
      compute: [{ id: 'container_apps', label: 'Container Apps', kind: 'containers', enabled: true }, { id: 'aks', label: 'AKS', kind: 'kubernetes', enabled: true }],
      databases: [
        { engine: 'postgres', label: 'Azure Database for PostgreSQL', versions: ['16', '15'], instance_classes: ['B_Standard_B1ms', 'GP_Standard_D2s_v3'] },
        { engine: 'redis', label: 'Azure Cache for Redis', versions: ['6'], instance_classes: ['C0', 'C1'] },
      ],
      onboarding: { script: 'create_azure_service_principal.sh', shell: 'bash' },
    },
    {
      id: 'byo', label: 'Your Kubernetes cluster', status: 'preview', available: true, regions: [],
      compute: [{ id: 'byo_k8s', label: 'Kubernetes (your cluster)', kind: 'kubernetes', enabled: true }],
      databases: [],
      default_compute: 'byo_k8s',
      onboarding: { script: 'create_k8s_service_account.sh', shell: 'bash' },
    },
  ],
  demo_mode: false,
};

const RANGE_SPEC = { '1h': [HOUR, 60], '6h': [6 * HOUR, 300], '24h': [DAY, 300], '7d': [7 * DAY, 3600] };
const METRIC_PROFILE = {
  [IDS.app.fleet]: { cpu: 38, mem: 61, rps: 420, p50: 18, scale: 1 },
  [IDS.app.telemetry]: { cpu: 57, mem: 72, rps: 1650, p50: 6, scale: 1 },
  [IDS.app.dashboard]: { cpu: 9, mem: 34, rps: 35, p50: 42, scale: 1, sleptAgo: 14 * HOUR },
  [IDS.app.route]: { cpu: 44, mem: 52, rps: 60, p50: 120, scale: 1 },
  [IDS.app.firmware]: { cpu: 6, mem: 21, rps: 12, p50: 30, scale: 1, deadAgo: 2 * HOUR },
  [IDS.app.sim]: { cpu: 71, mem: 66, rps: 8, p50: 900, scale: 1 },
};

function metrics(appId, range) {
  const r = RANGE_SPEC[range] ? range : '1h';
  const [span, period] = RANGE_SPEC[r];
  const now = Date.now();
  const end = now - (now % (period * 1000));
  const n = Math.round(span / (period * 1000));
  const p = METRIC_PROFILE[appId];
  const a = APPS.find((x) => x.id === appId);
  const names = ['cpu_percent', 'memory_percent', 'request_count', 'latency_p50_ms', 'latency_p95_ms', 'http_4xx', 'http_5xx', 'healthy_targets'];
  const series = Object.fromEntries(names.map((k) => [k, []]));
  for (let i = 0; i < n; i++) {
    const tMs = end - (n - 1 - i) * period * 1000;
    const t = iso(tMs);
    const age = now - tMs;
    const down = (p.sleptAgo && age < p.sleptAgo) || (p.deadAgo && age < p.deadAgo);
    const hourOfDay = new Date(tMs).getUTCHours();
    const diurnal = 0.65 + 0.35 * Math.sin(((hourOfDay - 9) / 24) * 2 * Math.PI);
    const jitter = (k) => 0.85 + 0.3 * noise(`${appId}:${k}`, Math.floor(tMs / 1000));
    const spike = noise(`${appId}:spike`, Math.floor(tMs / 1000)) > 0.97 ? 2.2 : 1;
    const reqs = down ? 0 : Math.round(p.rps * (period / 60) * diurnal * jitter('rps') * spike);
    const round1 = (v) => Math.round(v * 10) / 10;
    series.cpu_percent.push({ t, v: down ? 0 : round1(Math.min(98, p.cpu * diurnal * jitter('cpu') * (spike > 1 ? 1.5 : 1))) });
    series.memory_percent.push({ t, v: down ? 0 : round1(Math.min(97, p.mem * jitter('mem'))) });
    series.request_count.push({ t, v: reqs });
    series.latency_p50_ms.push({ t, v: down ? 0 : round1(p.p50 * jitter('p50') * (spike > 1 ? 1.8 : 1)) });
    series.latency_p95_ms.push({ t, v: down ? 0 : round1(p.p50 * 3.4 * jitter('p95') * (spike > 1 ? 2.6 : 1)) });
    series.http_4xx.push({ t, v: Math.round(reqs * 0.012 * jitter('4xx')) });
    series.http_5xx.push({ t, v: spike > 1 ? Math.round(reqs * 0.004) : noise(`${appId}:5xx`, i) > 0.9 ? 1 : 0 });
    series.healthy_targets.push({ t, v: down ? 0 : appId === IDS.app.telemetry ? 3 : 2 });
  }
  const inf = INFRAS.find((x) => x.id === a.infrastructure_id);
  return { range: r, period_seconds: period, compute_type: inf.compute_type, generated_at: iso(now), cached: false, series };
}

const BASE_MONTHLY = {
  [IDS.app.fleet]: 182.4, [IDS.app.telemetry]: 311.75, [IDS.app.dashboard]: 24.1,
  [IDS.app.route]: 96.3, [IDS.app.firmware]: 11.8, [IDS.app.sim]: 268.9,
};

function costs(infraId, monthsRaw) {
  const inf = INFRAS.find((i) => i.id === infraId);
  const months = Math.min(3, Math.max(1, Number(monthsRaw) || 1));
  const now = new Date();
  const start = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - (months - 1), 1));
  const estimate = inf.compute_type !== 'ecs_fargate';
  const source = estimate ? 'estimate' : 'actual';
  const factor = months - 1 + now.getUTCDate() / 30;
  const apps = APPS.filter((a) => a.infrastructure_id === infraId).map((a) => ({
    app: a.name,
    amount_usd: Math.round(BASE_MONTHLY[a.id] * factor * 100) / 100,
    source,
  }));
  const sharedBase = { [IDS.infra.prod]: 148.6, [IDS.infra.gcp]: 41.2, [IDS.infra.eks]: 73.0, [IDS.infra.azure]: 0.84 }[infraId] ?? 0;
  const note = {
    [IDS.infra.prod]: 'NAT gateway, Application Load Balancer, CloudWatch Logs and ECR storage shared by all apps.',
    [IDS.infra.gcp]: 'Serverless VPC connector, Artifact Registry storage and Cloud Logging.',
    [IDS.infra.eks]: 'EKS control plane and NAT gateway (estimated while the cluster provisions).',
    [IDS.infra.azure]: 'Log Analytics workspace created before provisioning failed.',
  }[infraId];
  return {
    infrastructure_id: infraId,
    compute_type: inf.compute_type,
    window_start: start.toISOString(),
    window_end: now.toISOString(),
    currency: 'USD',
    apps,
    shared: { amount_usd: Math.round(sharedBase * factor * 100) / 100, source, ...(note ? { note } : {}) },
    tag_activation: { activated: estimate ? null : true, reason: null },
    is_mock: false,
    cached: true,
  };
}

const PROVISIONING_LOGS = {
  [IDS.infra.prod]: {
    status: 'ACTIVE',
    lines: [
      'Initializing modules...',
      '- vpc in modules/vpc', '- ecs in modules/ecs', '- ecr in modules/ecr', '- alb in modules/alb', '- iam in modules/iam',
      'Terraform has been successfully initialized!',
      'module.vpc.aws_vpc.main: Refreshing state... [id=vpc-0a7f3c91d2e4b5861]',
      'module.alb.aws_lb.main: Refreshing state... [id=arn:aws:elasticloadbalancing:us-east-1:482910376512:loadbalancer/app/launchpad-production/7c2e91f0a3b4d5e6]',
      'module.ecs.aws_ecs_cluster.main: Modifying... [id=arn:aws:ecs:us-east-1:482910376512:cluster/launchpad-production]',
      'module.ecs.aws_ecs_cluster.main: Modifications complete after 2s',
      'Apply complete! Resources: 0 added, 1 changed, 0 destroyed.',
      'Outputs:', 'alb_dns = "launchpad-production-1284519730.us-east-1.elb.amazonaws.com"', 'cluster_name = "launchpad-production"',
    ],
    error: null,
  },
  [IDS.infra.eks]: {
    status: 'PROVISIONING',
    lines: [
      'Initializing modules...', '- vpc in modules/vpc', '- eks in modules/eks', '- ecr in modules/ecr', '- iam in modules/iam',
      'Terraform has been successfully initialized!',
      'module.vpc.aws_vpc.main: Creating...', 'module.vpc.aws_vpc.main: Creation complete after 3s [id=vpc-04e1b7c2a9d3f6058]',
      'module.vpc.aws_nat_gateway.main[0]: Creating...', 'module.vpc.aws_nat_gateway.main[0]: Still creating... [1m40s elapsed]',
      'module.vpc.aws_nat_gateway.main[0]: Creation complete after 1m52s [id=nat-0f2a8c71d4e9b3065]',
      'module.eks.aws_eks_cluster.main: Creating...',
      'module.eks.aws_eks_cluster.main: Still creating... [5m0s elapsed]',
      'module.eks.aws_eks_cluster.main: Still creating... [8m10s elapsed]',
    ],
    error: null,
  },
  [IDS.infra.gcp]: {
    status: 'ACTIVE',
    lines: [
      'Initializing provider plugins...', '- Installing hashicorp/google v6.12.0...',
      'google_project_service.run: Creation complete after 31s', 'google_artifact_registry_repository.apps: Creation complete after 4s',
      'google_vpc_access_connector.main: Creation complete after 2m3s',
      'Apply complete! Resources: 9 added, 0 changed, 0 destroyed.',
    ],
    error: null,
  },
  [IDS.infra.azure]: {
    status: 'ERROR',
    lines: [
      'Initializing provider plugins...', '- Installing hashicorp/azurerm v4.14.0...',
      'azurerm_resource_group.main: Creation complete after 2s [id=/subscriptions/5f2c8a91-3e47-4b6d-9a12-7c0e4d8b3f65/resourceGroups/launchpad-eu-staging]',
      'azurerm_log_analytics_workspace.main: Creation complete after 34s',
      'azurerm_container_app_environment.main: Creating...',
      '╷',
      '│ Error: creating Managed Environment "lp-eu-staging-env": unexpected status 409 (409 Conflict)',
      '│ MaxNumberOfRegionalEnvironmentsInSubExceeded: The subscription cannot have more than 1 environments in West Europe.',
      '╵',
    ],
    error: AZURE_ERROR,
  },
  [IDS.infra.pending]: { status: 'PENDING', lines: [], error: null },
};

function provisioningLogs(infraId) {
  const p = PROVISIONING_LOGS[infraId];
  const inf = INFRAS.find((i) => i.id === infraId);
  return {
    status: p.status,
    error_message: p.error,
    logs: p.lines.join('\n'),
    withheld_lines: p.lines.length ? 3 : 0,
    truncated: false,
    updated_at: inf.updated_at,
  };
}

const RUNTIME_LINES = {
  default: (a) => [
    `Listening on 0.0.0.0:${a.port}`,
    'GET /healthz 200 1.2ms',
    'GET /v1/robots?cursor=eyJpZCI6MTIwfQ 200 18.4ms',
    'POST /v1/jobs 201 42.7ms robot=AR-0412 job=pick-batch',
    'GET /v1/robots/AR-0198/heartbeat 200 3.1ms',
    'WARN slow query (212ms): SELECT * FROM jobs WHERE status = $1 ORDER BY created_at LIMIT 50',
    'POST /v1/jobs 409 6.0ms idempotency key replay',
    'GET /healthz 200 0.9ms',
  ],
  proxy: () => [
    '10.0.12.41 - - "GET /healthz HTTP/1.1" 200 2 "-" "ELB-HealthChecker/2.0"',
    '10.0.31.7 - - "POST /v1/jobs HTTP/1.1" 201 512 "-" "fleet-agent/3.8.1"',
    '10.0.31.7 - - "GET /v1/robots HTTP/1.1" 200 18342 "-" "operator-dashboard"',
  ],
};

function runtimeEvents(a, container) {
  const lines = container === 'proxy' ? RUNTIME_LINES.proxy() : RUNTIME_LINES.default(a);
  const bucket = Math.floor(Date.now() / 30_000) * 30_000;
  return lines.map((message, i) => ({ timestamp: iso(bucket - (lines.length - i) * 3000), message }));
}

function buildEvents(a, deployment, complete) {
  const sha = deployment?.commit_sha ?? hex(`${a.id}:building`);
  const base = deployment ? Date.parse(deployment.created_at) : Date.parse(a.updated_at) - 30_000;
  const init = [
    `Fetching https://github.com/acme-robotics/${a.name}.git (branch ${a.branch})`,
    `HEAD is now at ${sha.slice(0, 7)}`,
    'Uploading build context (2.4 MiB)',
  ];
  const kaniko = [
    `INFO[0000] Resolved base name python:3.12-slim to builder`,
    'INFO[0002] Retrieving image manifest python:3.12-slim',
    'INFO[0004] Built cross stage deps: map[]',
    'INFO[0005] RUN pip install --no-cache-dir -r requirements.txt',
    'Collecting fastapi==0.115.6',
    'Collecting ortools==9.11.4210',
    'Successfully installed fastapi-0.115.6 ortools-9.11.4210 uvicorn-0.32.1',
    'INFO[0041] Taking snapshot of full filesystem...',
  ];
  const tail = complete
    ? deployment?.status === 'FAILED'
      ? ['ERROR: process "/bin/sh -c pip install --no-cache-dir -r requirements.txt" did not complete successfully: exit code 1']
      : [`INFO[0058] Pushing image to ${deployment.image_tag}`, 'INFO[0063] Pushed image successfully']
    : ['INFO[0044] COPY . /app'];
  const events = [
    ...init.map((message) => ({ message, container: 'init' })),
    ...[...kaniko, ...tail].map((message) => ({ message, container: 'kaniko' })),
  ];
  return events.map((e, i) => ({ timestamp: iso(base + i * 4000), ...e }));
}

function corsHeaders(req) {
  return {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Methods': 'GET, POST, PUT, PATCH, DELETE, OPTIONS',
    'Access-Control-Allow-Headers':
      req.headers['access-control-request-headers'] ||
      'Authorization, Content-Type, Accept, Last-Event-ID, X-Requested-With, X-Internal-Token, X-Request-Id',
    'Access-Control-Expose-Headers': 'Content-Disposition, Retry-After, X-Request-Id',
    'Access-Control-Max-Age': '600',
  };
}

function send(res, req, status, body) {
  const payload = body === undefined ? '' : JSON.stringify(body);
  res.writeHead(status, { ...corsHeaders(req), 'Content-Type': 'application/json' });
  res.end(payload);
}

function sse(res, req, frames, endReason) {
  res.writeHead(200, {
    ...corsHeaders(req),
    'Content-Type': 'text/event-stream',
    'Cache-Control': 'no-cache',
    Connection: 'keep-alive',
  });
  res.write(': fixture stream\n\n');
  let i = 0;
  const tick = () => {
    if (res.writableEnded) return;
    if (i < frames.length) {
      res.write(`id: ${frames[i].id}\nevent: message\ndata: ${JSON.stringify({ events: frames[i].events })}\n\n`);
      i += 1;
      setTimeout(tick, 250);
      return;
    }
    res.write(`event: end\ndata: ${JSON.stringify({ reason: endReason })}\n\n`);
    res.end();
  };
  setTimeout(tick, 100);
}

function chunk(events, size, prefix) {
  const out = [];
  for (let i = 0; i < events.length; i += size) out.push({ id: `${prefix}-${i + size}`, events: events.slice(i, i + size) });
  return out;
}

function orgFromRequest(req) {
  const auth = req.headers.authorization || '';
  const claims = decodeJwt(auth.replace(/^Bearer\s+/i, ''));
  return claims?.org_id ?? ORG_TEAM_ID;
}

const visibleInfras = (req) => (orgFromRequest(req) === ORG_PERSONAL_ID ? [] : INFRAS);

async function readBody(req) {
  const chunks = [];
  for await (const c of req) chunks.push(c);
  const raw = Buffer.concat(chunks).toString('utf8');
  try {
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}

const findInfra = (id) => INFRAS.find((i) => i.id === id);
const findApp = (id) => APPS.find((a) => a.id === id);
const notFound = (res, req, what) => send(res, req, 404, { error: `${what} not found` });

// ---- Teardown, cost and trial-mode fixtures -------------------------------------------------------
// Nuke state per infrastructure id (none | running | failed | failed-policy | completed-clean | completed-manual).
// Defaults: production has no run (dialog shows the plan), warehouse-edge has no run and a 409 plan (no teardown for
// the provider), robotics-eu RUNNING, ml-research FAILED (customer action), eu-staging FAILED (policy refresh),
// factory-floor COMPLETED with manual items. `PUT /__fixture/nuke/<id>/<state>` switches one (completed-clean for any).
const NUKE_STATE = {
  [IDS.infra.prod]: 'none',
  [IDS.infra.pending]: 'none',
  [IDS.infra.eks]: 'running',
  [IDS.infra.gcp]: 'failed',
  [IDS.infra.azure]: 'failed-policy',
  [IDS.infra.byo]: 'completed-manual',
};

function resource(kind, id, o = {}) {
  return {
    kind, type: kind, id, name: o.name ?? '', location: o.location ?? '', billable: o.usd != null && o.usd > 0, usd_per_day: o.usd ?? null,
    owner: o.owner ?? 'terraform', status: o.status ?? 'present', reason: o.reason ?? '', manual_commands: o.cmds ?? [], link: o.link ?? '',
  };
}

const PLAN_RESOURCES = [
  resource('aws_vpc', 'vpc-0a7f3c91d2e4b5861', { name: 'launchpad-production', location: 'us-east-1' }),
  resource('aws_nat_gateway', 'nat-0e11c2d3a4b5f6071', { name: 'launchpad-production-nat', location: 'us-east-1', usd: 1.08 }),
  resource('aws_lb', 'arn:aws:elasticloadbalancing:us-east-1:482910376512:loadbalancer/app/launchpad-production/7c2e91f0a3b4d5e6', { name: 'launchpad-production', location: 'us-east-1', usd: 0.54 }),
  resource('aws_ecs_cluster', 'launchpad-production', { location: 'us-east-1', usd: 0 }),
  resource('aws_db_instance', 'launchpad-production-postgres', { name: 'orders-db', location: 'us-east-1', usd: 0.41 }),
  resource('aws_ecr_repository', '482910376512.dkr.ecr.us-east-1.amazonaws.com/launchpad-production', { owner: 'sweep', location: 'us-east-1', reason: '37 images, not owned by Terraform' }),
  resource('aws_cloudwatch_log_group', '/ecs/launchpad-production/fleet-api', { owner: 'sweep', location: 'us-east-1' }),
  resource('aws_iam_role', 'LaunchpadDeploymentRole', { owner: 'access', location: 'global', status: 'manual', reason: 'An AWS role cannot delete itself.', cmds: ['bash delete_aws_role.sh --account-id 482910376512'] }),
  resource('aws_iam_openid_connect_provider', 'launchpad1.aklamaash.me', { owner: 'access', location: 'global' }),
  resource('sealed_credential', 'provider-identity', { owner: 'data', name: 'Sealed credentials and provider identity' }),
  resource('github:webhook', 'acme-robotics/fleet-api', { owner: 'access', status: 'manual', name: 'Webhook on acme-robotics/fleet-api', reason: 'Launchpad never edits your repositories; remove the webhook you added.', link: 'https://github.com/acme-robotics/fleet-api/settings/hooks' }),
];

function nukePlan(id, retain) {
  const resources = PLAN_RESOURCES.map((r) => (retain && r.kind === 'aws_db_instance' ? { ...r, status: 'retained', reason: 'Final snapshot kept at your request' } : r));
  return {
    infrastructure_id: id, provider: 'aws', options: { retain_snapshots: retain }, resources,
    usd_per_day: Math.round(resources.reduce((s, r) => s + (r.usd_per_day ?? 0), 0) * 100) / 100,
    shared_with: id === IDS.infra.prod ? ['staging-aws (us-east-2)'] : [], legacy: false,
  };
}

const NUKE_STEPS = {
  running: [
    ['apps', 'Delete applications', 'success'], ['custom_domains', 'Remove custom domains', 'success'], ['destroy', 'Destroy resources', 'success'],
    ['sweep', 'Sweep for strays', 'running'], ['verify', 'Verify nothing is left', 'pending'], ['revoke_access', 'Remove access', 'pending'],
  ],
};

const RUNNING_RESOURCES = [
  resource('aws_ecs_service', 'fleet-api', { location: 'eu-west-1', status: 'deleted' }),
  resource('aws_eks_cluster', 'launchpad-robotics-eu', { location: 'eu-west-1', usd: 2.4, status: 'deleted' }),
  resource('aws_nat_gateway', 'nat-0aa1c2d3a4b5f6071', { location: 'eu-west-1', usd: 1.08, status: 'present' }),
  resource('aws_security_group', 'sg-0d73e4f5a6b7c8293', { location: 'eu-west-1', status: 'failed', reason: 'DependencyViolation: has a dependent object' }),
  resource('aws_ecr_repository', 'launchpad-robotics-eu', { owner: 'sweep', location: 'eu-west-1', status: 'present' }),
  resource('aws_iam_role', 'LaunchpadDeploymentRole', { owner: 'access', location: 'global', status: 'manual', reason: 'An AWS role cannot delete itself.' }),
];

const GCP_LEFTOVERS = [
  resource('google_compute_network', 'lp-ml-research-vpc', { name: 'lp-ml-research-vpc', location: 'us-central1', usd: 0, status: 'failed', reason: 'The network resource is already being used by firewall rules',
    cmds: ['gcloud compute networks delete lp-ml-research-vpc --project acme-robotics-ml --quiet'] }),
  resource('google_iam_workload_identity_pool', 'launchpad-pool', { owner: 'access', location: 'global', status: 'manual', usd: 0.12, reason: 'Needs your identity to delete.',
    cmds: ['bash delete_gcp_launchpad.sh --project acme-robotics-ml'], link: 'https://console.cloud.google.com/iam-admin/workload/pools?project=acme-robotics-ml' }),
];

const AZURE_LEFTOVERS = [
  resource('azurerm_container_app_environment', 'lp-eu-staging-env', { location: 'westeurope', usd: 0.9, status: 'failed', reason: 'AuthorizationFailed: the client does not have authorization to perform action Microsoft.App/managedEnvironments/delete' }),
];

const CERT_BASE = (id, name, provider, account, region) => ({
  infrastructure_id: id, infrastructure_name: name, provider, account, region, issued_at: iso(BOOT - 12 * MIN), checker: 'launchpad',
  checked_scopes: [`${provider} account ${account}`, `region ${region}`, 'tag launchpad:infra'], deleted: 14, retained: [], manual: [],
  usd_per_day_remaining: 0, nothing_billable_left: true, access_removed: true, simulated: false,
});

function nukeStatus(id) {
  const state = NUKE_STATE[id] ?? 'none';
  if (state === 'none') return null;
  const inf = findInfra(id);
  const base = { infrastructure_id: id, provider: inf.cloud_provider, options: { retain_snapshots: false }, started_at: iso(BOOT - 20 * MIN), finished_at: null, report: {}, resources: [], leftovers: [] };
  if (state === 'running') {
    return { ...base, status: 'RUNNING', phase: 'SWEEPING', resources: RUNNING_RESOURCES,
      steps: NUKE_STEPS.running.map(([key, label, status]) => ({ key, label, status, detail: null })) };
  }
  if (state === 'failed') {
    return { ...base, status: 'FAILED', phase: 'VERIFYING', finished_at: iso(BOOT - 2 * MIN), leftovers: GCP_LEFTOVERS, resources: GCP_LEFTOVERS,
      steps: [
        { key: 'destroy', label: 'Destroy resources', status: 'failed', detail: 'terraform destroy exited 1: Error deleting Network: resourceInUseByAnotherResource' },
        { key: 'revoke_access', label: 'Remove access', status: 'customer_action_required', detail: 'Launchpad can no longer reach project acme-robotics-ml (403 on iam.googleapis.com). Run the removal script in your own project to finish, then retry.' },
      ] };
  }
  if (state === 'failed-policy') {
    return { ...base, status: 'FAILED', phase: 'DESTROYING', finished_at: iso(BOOT - 2 * MIN), leftovers: AZURE_LEFTOVERS, resources: AZURE_LEFTOVERS,
      steps: [{ key: 'destroy', label: 'Destroy resources', status: 'policy_refresh_required', detail: null }] };
  }
  const steps = ['apps', 'destroy', 'sweep', 'verify', 'revoke_access'].map((key) => ({ key, label: key, status: 'success', detail: null }));
  if (state === 'completed-clean') {
    const c = { ...CERT_BASE(id, inf.name, inf.cloud_provider, inf.code, inf.region), simulated: true };
    return { ...base, status: 'COMPLETED', phase: 'DELETED', finished_at: iso(BOOT - 12 * MIN), steps, report: { certificate: c } };
  }
  const c = {
    ...CERT_BASE(id, inf.name, inf.cloud_provider, inf.code, 'cluster factory-k3s'), deleted: 9, access_removed: false, nothing_billable_left: false, usd_per_day_remaining: 0.07,
    retained: [resource('volume', 'pvc-3f1a9c7e-2b44-4d1e-8a60-5c9d7e21b0a4', { name: 'fleet-api-data (Retain volume)', usd: 0.07, status: 'retained', reason: 'Retain reclaim policy; Launchpad cannot delete volumes outside its namespace',
      cmds: ['kubectl delete pv pvc-3f1a9c7e-2b44-4d1e-8a60-5c9d7e21b0a4'] })],
    manual: [
      resource('k8s_namespace', 'launchpad', { name: 'launchpad', owner: 'access', status: 'manual', reason: 'A namespace-scoped token cannot delete its own namespace.',
        cmds: ['bash delete_k8s_service_account.sh --namespace launchpad --service-account launchpad-deployer'], link: 'https://k8s.factory.acme-robotics.example/dashboard' }),
      resource('github:webhook', 'acme-robotics/firmware-registry', { owner: 'access', status: 'manual', name: 'Webhook on acme-robotics/firmware-registry', reason: 'Launchpad never edits your repositories; remove the webhook you added.', link: 'https://github.com/acme-robotics/firmware-registry/settings/hooks' }),
    ],
  };
  return { ...base, status: 'COMPLETED', phase: 'DELETED', finished_at: iso(BOOT - 12 * MIN), steps, report: { certificate: c } };
}

const baselineCost = (items) => {
  const usd = Math.round(items.reduce((s, i) => s + i.usd_per_day, 0) * 100) / 100;
  return { items, usd_per_day: usd, usd_per_month: Math.round(usd * 30 * 100) / 100, as_of: '2026-06', basis: "On-demand list prices in each provider's cheapest common US region, rounded. Estimates for the always-on baseline Launchpad creates before any app runs; traffic, storage and app compute come on top." };
};

const COST_ITEMS = {
  [IDS.infra.prod]: [
    { label: 'NAT gateway', usd_per_day: 1.08 }, { label: 'Application load balancer', usd_per_day: 0.54 },
    { label: 'postgres database (db.t3.small)', usd_per_day: 0.82 }, { label: 'App fleet-api', usd_per_day: 1.97 }, { label: 'App telemetry-ingest', usd_per_day: 1.97 },
  ],
  [IDS.infra.gcp]: [{ label: 'Cloud Run baseline', usd_per_day: 0.12 }, { label: 'App sim-runner', usd_per_day: 0.46 }],
  [IDS.infra.byo]: [{ label: 'Your cluster (not billed by Launchpad)', usd_per_day: 0 }],
};

const COMPUTE_BASELINE = {
  ecs_fargate: [{ label: 'NAT gateway', usd_per_day: 1.08 }, { label: 'Application load balancer', usd_per_day: 0.54 }],
  eks: [{ label: 'EKS control plane', usd_per_day: 2.4 }, { label: 'NAT gateway', usd_per_day: 1.08 }, { label: 'Application load balancer', usd_per_day: 0.54 }],
  cloud_run: [{ label: 'Cloud Run baseline', usd_per_day: 0.12 }],
  gke_autopilot: [{ label: 'GKE Autopilot cluster fee', usd_per_day: 2.4 }],
  container_apps: [{ label: 'Container Apps environment', usd_per_day: 0.9 }],
  aks: [{ label: 'AKS control plane (Free tier) and nodes', usd_per_day: 2.2 }],
  byo_k8s: [{ label: 'Your cluster (not billed by Launchpad)', usd_per_day: 0 }],
};
for (const p of CAPABILITIES.providers) for (const c of p.compute) c.baseline_cost = baselineCost(COMPUTE_BASELINE[c.id] ?? []);

const estimateFor = (id) => baselineCost(COST_ITEMS[id] ?? [{ label: 'Compute baseline', usd_per_day: 0.54 }]);

const RUNNING_ROWS = INFRAS.map((i) => ({
  infrastructure_id: i.id, name: i.name, provider: i.cloud_provider, compute_type: i.compute_type,
  simulated: i.id === IDS.infra.byo || i.id === IDS.infra.pending, usd_per_day: estimateFor(i.id).usd_per_day,
}));

let ORG_TTL_DEFAULT = 72;
findInfra(IDS.infra.gcp).expires_at = iso(BOOT + 76 * HOUR);

const routes = [];
const route = (method, pattern, handler) => {
  const keys = [];
  const re = new RegExp(`^${pattern.replace(/:(\w+)/g, (_, k) => (keys.push(k), '([^/]+)'))}$`);
  routes.push({ method, re, keys, handler });
};

route('GET', '/api/user/me', ({ res, req }) => send(res, req, 200, CURRENT_USER));
route('POST', '/api/auth/login', ({ res, req }) => {
  const { accessToken, refreshToken } = forgeTokens();
  send(res, req, 200, { access_token: accessToken, refresh_token: refreshToken, user: CURRENT_USER });
});
route('POST', '/api/auth/refresh', ({ res, req, body }) => {
  const org = decodeJwt(body.token)?.org_id ?? ORG_TEAM_ID;
  const { accessToken, refreshToken } = forgeTokens(org);
  send(res, req, 200, { access_token: accessToken, refresh_token: refreshToken });
});
route('POST', '/api/auth/switch-org', ({ res, req, body }) => {
  if (!ORGS.some((o) => o.id === body.organization_id)) return notFound(res, req, 'Organization');
  const { accessToken, refreshToken } = forgeTokens(body.organization_id);
  send(res, req, 200, { access_token: accessToken, refresh_token: refreshToken });
});
route('POST', '/api/auth/revoke', ({ res, req }) => send(res, req, 200, { revoked: true }));
route('GET', '/api/auth/invited-users', ({ res, req }) => send(res, req, 200, INVITED_USERS));
route('POST', '/api/auth/register', ({ res, req }) => send(res, req, 201, { message: 'User invited', user_id: randomUUID() }));
route('DELETE', '/api/auth/invited-users/:id', ({ res, req }) => send(res, req, 200, { removed: true, deleted_account: false }));

route('GET', '/api/organizations', ({ res, req }) => send(res, req, 200, ORGS));
route('POST', '/api/organizations', ({ res, req, body }) => send(res, req, 201, { id: randomUUID(), name: body.name || 'New organization', role: 'owner', is_personal: false }));
route('PATCH', '/api/organizations/:id', ({ res, req, p, body }) => send(res, req, 200, { id: p.id, name: body.name }));
route('GET', '/api/organizations/:id/members', ({ res, req, p }) => {
  if (p.id === ORG_PERSONAL_ID) return send(res, req, 200, MEMBERS.slice(0, 1).map(({ user_id, ...m }) => m));
  if (p.id !== ORG_TEAM_ID) return notFound(res, req, 'Organization');
  send(res, req, 200, MEMBERS.map(({ user_id, ...m }) => m));
});
route('GET', '/api/organizations/:id/invitations', ({ res, req, p }) => send(res, req, 200, p.id === ORG_TEAM_ID ? INVITATIONS : []));
route('POST', '/api/organizations/:id/invitations', ({ res, req }) => send(res, req, 201, {}));
route('DELETE', '/api/organizations/:id/invitations/:inv', ({ res, req }) => send(res, req, 204));
route('PATCH', '/api/organizations/:id/members/:acct', ({ res, req }) => send(res, req, 200, {}));
route('DELETE', '/api/organizations/:id/members/:acct', ({ res, req }) => send(res, req, 204));
route('POST', '/api/organizations/:id/transfer-ownership', ({ res, req }) => send(res, req, 200, {}));
route('POST', '/api/invitations/accept', ({ res, req }) => send(res, req, 200, { organization_id: ORG_TEAM_ID, role: 'developer' }));

route('GET', '/api/aws/regions', ({ res, req }) => send(res, req, 200, AWS_REGIONS));
route('GET', '/api/infrastructures/capabilities', ({ res, req }) => send(res, req, 200, CAPABILITIES));
route('GET', '/api/infrastructures/running-costs', ({ res, req }) => {
  const real = RUNNING_ROWS.filter((r) => !r.simulated);
  const total = Math.round(real.reduce((x, r) => x + r.usd_per_day, 0) * 100) / 100;
  send(res, req, 200, { infrastructures: RUNNING_ROWS, usd_per_day: total, usd_per_month: Math.round(total * 30 * 100) / 100, as_of: iso(Date.now()) });
});
route('POST', '/api/infrastructures/script-api-key', ({ res, req }) => send(res, req, 201, { api_key: `lpk_${hex('script-key', 40)}` }));
route('GET', '/api/infrastructures', ({ res, req }) => send(res, req, 200, visibleInfras(req)));
route('POST', '/api/infrastructures', ({ res, req, body }) => {
  const base = findInfra(IDS.infra.pending);
  const sameCloud = INFRAS.find((i) => i.cloud_provider === body.cloud_provider);
  const created = {
    ...base,
    id: randomUUID(),
    name: body.name || 'new-infra',
    cloud_provider: body.cloud_provider ?? base.cloud_provider,
    provider_status: sameCloud?.provider_status ?? base.provider_status,
    compute_type: body.compute_type ?? base.compute_type,
    code: body.code ?? base.code,
    region: body.region ?? base.region,
    metadata: { ...(base.metadata ?? {}), ...(body.metadata ?? {}) },
    max_cpu: body.max_cpu ?? base.max_cpu,
    max_memory: body.max_memory ?? base.max_memory,
    created_at: iso(Date.now()),
    updated_at: iso(Date.now()),
  };
  send(res, req, 201, { ...created, onboarding_token: `lpo_${hex(created.id, 40)}` });
});
route('GET', '/api/infrastructures/:id', ({ res, req, p }) => {
  const inf = visibleInfras(req).find((i) => i.id === p.id);
  inf ? send(res, req, 200, inf) : notFound(res, req, 'Infrastructure');
});
route('DELETE', '/api/infrastructures/:id', ({ res, req }) => send(res, req, 204));
route('PATCH', '/api/infrastructures/:id/update', ({ res, req, p, body }) => {
  const inf = findInfra(p.id);
  inf ? send(res, req, 200, { ...inf, ...body }) : notFound(res, req, 'Infrastructure');
});
route('POST', '/api/infrastructures/:id/reprovision', ({ res, req }) => send(res, req, 202, { status: 'queued' }));
route('POST', '/api/infrastructures/:id/reissue-token', ({ res, req, p }) => {
  const inf = findInfra(p.id);
  inf ? send(res, req, 200, { ...inf, onboarding_token: `lpo_${hex(`${p.id}:${Date.now()}`, 40)}` }) : notFound(res, req, 'Infrastructure');
});
route('DELETE', '/api/infrastructures/:id/users/:uid', ({ res, req }) => send(res, req, 204));
route('GET', '/api/infrastructures/:id/validation', ({ res, req, p }) => {
  const count = APPS.filter((a) => a.infrastructure_id === p.id).length;
  send(res, req, 200, { can_delete: count === 0, app_count: count });
});
route('GET', '/api/infrastructures/:id/logs', ({ res, req, p }) => (PROVISIONING_LOGS[p.id] ? send(res, req, 200, provisioningLogs(p.id)) : notFound(res, req, 'Infrastructure')));
route('GET', '/api/infrastructures/:id/costs', ({ res, req, p, q }) => (findInfra(p.id) ? send(res, req, 200, costs(p.id, q.get('months'))) : notFound(res, req, 'Infrastructure')));
route('GET', '/api/infrastructures/:id/nuke/plan', ({ res, req, p, q }) => {
  if (!findInfra(p.id)) return notFound(res, req, 'Infrastructure');
  if (p.id === IDS.infra.pending) return send(res, req, 409, { error: 'Google Cloud, Azure and Kubernetes teardown is not available for this infrastructure yet; only simulated infrastructures can be deleted.' });
  send(res, req, 200, nukePlan(p.id, q.get('retain_snapshots') === 'true'));
});
route('GET', '/api/infrastructures/:id/nuke', ({ res, req, p }) => {
  const s = findInfra(p.id) && nukeStatus(p.id);
  s ? send(res, req, 200, s) : send(res, req, 404, { error: 'No teardown has been started for this infrastructure.' });
});
route('POST', '/api/infrastructures/:id/nuke', ({ res, req, p, body }) => {
  if (!findInfra(p.id)) return notFound(res, req, 'Infrastructure');
  if (body.confirm_name !== findInfra(p.id).name) return send(res, req, 400, { error: 'Invalid request' });
  if ((NUKE_STATE[p.id] ?? 'none') === 'none') NUKE_STATE[p.id] = 'running';
  send(res, req, 202, nukeStatus(p.id));
});
route('POST', '/api/infrastructures/:id/nuke/report-token', ({ res, req, p, body }) => {
  const inf = findInfra(p.id);
  if (!inf) return notFound(res, req, 'Infrastructure');
  const token = `lpr_${hex(`report:${p.id}`, 40)}`;
  const reportUrl = `${body.origin || 'http://localhost:3000'}/api/infrastructures/nuke/customer-report`;
  send(res, req, 200, {
    command: `LAUNCHPAD_INFRA_ID=${p.id} LAUNCHPAD_REPORT_TOKEN=${token} LAUNCHPAD_REPORT_URL=${reportUrl} bash delete_k8s_service_account.sh --namespace launchpad --service-account launchpad-deployer`,
    report_url: reportUrl, expires_at: iso(Date.now() + 30 * DAY),
  });
});
route('PUT', '/__fixture/nuke/:id/:state', ({ res, req, p }) => { NUKE_STATE[p.id] = p.state; send(res, req, 200, { id: p.id, state: p.state }); });
route('GET', '/api/infrastructures/:id/cost-hints', ({ res, req, p }) => {
  const inf = findInfra(p.id);
  if (!inf) return notFound(res, req, 'Infrastructure');
  const idle = p.id === IDS.infra.prod;
  send(res, req, 200, {
    infrastructure_id: p.id, estimate: estimateFor(p.id),
    idle: { idle, idle_days: idle ? 19 : 1, threshold_days: 7, last_activity_at: iso(BOOT - (idle ? 19 : 1) * DAY), basis: 'deploys' },
  });
});
route('POST', '/api/infrastructures/:id/ttl', ({ res, req, p, body }) => {
  const inf = findInfra(p.id);
  if (!inf) return notFound(res, req, 'Infrastructure');
  if (body.extend_hours != null) {
    if (!inf.expires_at) return send(res, req, 400, { error: 'this infrastructure has no timer to extend; set one with hours' });
    inf.expires_at = iso(Math.min(Date.parse(inf.expires_at) + body.extend_hours * HOUR, Date.now() + 720 * HOUR));
  } else {
    inf.expires_at = body.hours == null ? null : iso(Date.now() + body.hours * HOUR);
  }
  send(res, req, 200, { expires_at: inf.expires_at });
});
route('GET', '/api/organizations/ttl-default', ({ res, req }) => send(res, req, 200, { organization_id: ORG_TEAM_ID, default_ttl_hours: ORG_TTL_DEFAULT }));
route('PUT', '/api/organizations/ttl-default', ({ res, req, body }) => {
  ORG_TTL_DEFAULT = body.default_ttl_hours ?? null;
  send(res, req, 200, { organization_id: ORG_TEAM_ID, default_ttl_hours: ORG_TTL_DEFAULT });
});
route('POST', '/api/infrastructures/:id/cfn-verify', ({ res, req, p }) =>
  send(res, req, 202, { status: 'accepted', infrastructure_id: p.id, is_cloud_authenticated: true, policy_version: POLICY_VERSION, cfn_stack_name: findInfra(p.id)?.cfn_stack_name ?? null }));
route('POST', '/api/infrastructures/:id/cfn-refresh', ({ res, req, p }) => {
  const inf = findInfra(p.id);
  send(res, req, 200, {
    infrastructure_id: p.id, stack_name: inf?.cfn_stack_name ?? 'LaunchpadOnboarding', change_set_id: `arn:aws:cloudformation:us-east-1:482910376512:changeSet/lp-refresh-v9/${hex('cs', 8)}`,
    target_compute_type: inf?.compute_type ?? 'ecs_fargate', review_url: 'https://console.aws.amazon.com/cloudformation/home?region=us-east-1#/stacks/changesets',
  });
});
route('POST', '/api/infrastructures/:id/exit', ({ res, req }) => send(res, req, 200, { status: 'exited', dns_teardown: 'complete' }));
route('GET', '/api/infrastructures/:id/evidence-pack', ({ res, req, p }) => send(res, req, 200, { infrastructure_id: p.id, generated_at: iso(Date.now()), policy_version: POLICY_VERSION }));
route('GET', '/api/infrastructures/:id/exit-export', ({ res, req, p }) => send(res, req, 200, { infrastructure_id: p.id, generated_at: iso(Date.now()) }));

route('GET', '/api/infrastructures/:id/databases', ({ res, req, p }) => send(res, req, 200, p.id === IDS.infra.prod ? DATABASES : []));
route('POST', '/api/infrastructures/:id/databases', ({ res, req, body }) =>
  send(res, req, 201, { ...DATABASES[1], id: randomUUID(), name: body.name, engine: body.engine, engine_version: body.engine_version, instance_class: body.instance_class, status: 'PENDING', created_at: iso(Date.now()), updated_at: iso(Date.now()) }));
route('GET', '/api/infrastructures/:id/databases/:db', ({ res, req, p }) => {
  const db = DATABASES.find((d) => d.id === p.db);
  db ? send(res, req, 200, db) : notFound(res, req, 'Database');
});
route('DELETE', '/api/infrastructures/:id/databases/:db', ({ res, req, p }) => {
  const db = DATABASES.find((d) => d.id === p.db);
  db ? send(res, req, 200, { ...db, status: 'DELETING' }) : notFound(res, req, 'Database');
});

route('GET', '/api/infrastructures/:id/custom-domains', ({ res, req, p }) => send(res, req, 200, p.id === IDS.infra.prod ? CUSTOM_DOMAINS : []));
route('POST', '/api/infrastructures/:id/custom-domains', ({ res, req, body }) =>
  send(res, req, 201, { ...CUSTOM_DOMAINS[1], id: randomUUID(), application_id: body.application_id, hostname: body.hostname, created_at: iso(Date.now()) }));
route('POST', '/api/infrastructures/:id/custom-domains/:dom/verify', ({ res, req, p }) => {
  const d = CUSTOM_DOMAINS.find((x) => x.id === p.dom);
  d ? send(res, req, 200, d) : notFound(res, req, 'Custom domain');
});
route('DELETE', '/api/infrastructures/:id/custom-domains/:dom', ({ res, req }) => send(res, req, 204));

const GITHUB_REPOS = [
  { full_name: 'mayachen-acme/hello-launchpad', html_url: 'https://github.com/mayachen-acme/hello-launchpad', default_branch: 'main', private: false, description: 'Sample app: one Dockerfile, port 8080, answers 200 on /', pushed_at: ago(2 * DAY) },
  { full_name: 'acme-robotics/storefront', html_url: 'https://github.com/acme-robotics/storefront', default_branch: 'main', private: true, description: 'Next.js storefront', pushed_at: ago(4 * HOUR) },
  { full_name: 'acme-robotics/orders-api', html_url: 'https://github.com/acme-robotics/orders-api', default_branch: 'develop', private: true, description: 'FastAPI service with a Dockerfile under services/api', pushed_at: ago(9 * DAY) },
  { full_name: 'acme-robotics/no-dockerfile', html_url: 'https://github.com/acme-robotics/no-dockerfile', default_branch: 'main', private: true, description: 'A static site with no Dockerfile yet', pushed_at: ago(30 * DAY) },
];
route('GET', '/api/applications/github/repos', ({ res, req, q }) => {
  const needle = (q.get('q') || '').toLowerCase();
  send(res, req, 200, { repositories: GITHUB_REPOS.filter((r) => !needle || r.full_name.includes(needle) || r.description.toLowerCase().includes(needle)) });
});
route('GET', '/api/applications/github/repo-info', ({ res, req, q }) => {
  const url = q.get('url') || '';
  const m = /github\.com\/([^/]+)\/([^/#?]+)/.exec(url);
  if (!m) return send(res, req, 400, { error: 'Could not parse a GitHub owner/repo from the configured remote URL', code: 'invalid_repository_url' });
  const repo = m[2].replace(/\.git$/, '');
  const branch = q.get('branch') || (repo === 'orders-api' ? 'develop' : 'main');
  const layouts = {
    'orders-api': { dockerfiles: ['services/api/Dockerfile', 'services/worker/Dockerfile'], dockerfile_path: 'services/api/Dockerfile', port: 8000 },
    storefront: { dockerfiles: ['Dockerfile'], dockerfile_path: 'Dockerfile', port: 3000 },
    'no-dockerfile': { dockerfiles: [], dockerfile_path: null, port: null },
  };
  const layout = layouts[repo] || { dockerfiles: ['Dockerfile'], dockerfile_path: 'Dockerfile', port: 8080 };
  send(res, req, 200, { full_name: `${m[1]}/${repo}`, default_branch: repo === 'orders-api' ? 'develop' : 'main', branch, ...layout, suggested_name: repo.toLowerCase() });
});
route('GET', '/api/applications', ({ res, req, q }) => {
  const infraId = q.get('infrastructure_id');
  const allowed = new Set(visibleInfras(req).map((i) => i.id));
  send(res, req, 200, APPS.filter((a) => allowed.has(a.infrastructure_id) && (!infraId || a.infrastructure_id === infraId)));
});
route('POST', '/api/applications', ({ res, req, body }) =>
  send(res, req, 201, { ...APPS[0], id: randomUUID(), name: body.name, infrastructure_id: body.infrastructure_id, status: 'CREATED', deployment_url: null, host_url: null, created_at: iso(Date.now()), updated_at: iso(Date.now()) }));
route('GET', '/api/applications/:id', ({ res, req, p }) => {
  const a = findApp(p.id);
  a && visibleInfras(req).some((i) => i.id === a.infrastructure_id) ? send(res, req, 200, a) : notFound(res, req, 'Application');
});
route('PATCH', '/api/applications/:id/update', ({ res, req, p, body }) => {
  const a = findApp(p.id);
  a ? send(res, req, 200, { ...a, ...body }) : notFound(res, req, 'Application');
});
route('DELETE', '/api/applications/:id', ({ res, req }) => send(res, req, 204));
for (const action of ['deploy', 'sleep', 'wake']) route('POST', `/api/applications/:id/${action}`, ({ res, req }) => send(res, req, 202, { status: 'queued' }));
route('POST', '/api/applications/:id/resume-auto-deploy', ({ res, req }) => send(res, req, 200, { auto_deploy_paused: false }));
route('POST', '/api/applications/:id/webhook-secret', ({ res, req, p }) =>
  send(res, req, 200, {
    webhook_url: `http://localhost:${PORT}/api/webhooks/github/${p.id}`,
    secret: hex(`whsec:${p.id}`, 48),
    instructions: 'In GitHub: Settings > Webhooks > Add webhook. Content type application/json, events: push.',
  }));
route('GET', '/api/applications/:id/deployments', ({ res, req, p }) => (DEPLOYMENTS[p.id] ? send(res, req, 200, DEPLOYMENTS[p.id]) : notFound(res, req, 'Application')));
route('GET', '/api/applications/:id/deployments/:dep/preview', ({ res, req, p }) => {
  const a = findApp(p.id);
  const d = DEPLOYMENTS[p.id]?.find((x) => x.id === p.dep);
  if (!a || !d) return notFound(res, req, 'Deployment');
  send(res, req, 200, {
    deployment_id: d.id, image_tag: d.image_tag, commit_sha: d.commit_sha, compute_type: d.compute_type,
    cpu: a.cpu / 1024, memory: a.memory / 1024, port: a.port, deployed_at: d.created_at,
    added_keys: ['FEATURE_BATCH_DISPATCH'], removed_keys: [], values_changed: true,
  });
});
route('POST', '/api/applications/:id/deployments/:dep/rollback', ({ res, req }) => send(res, req, 202, { status: 'queued' }));
route('GET', '/api/applications/:id/deployments/:dep/build-logs', ({ res, req, p, q }) => {
  const a = findApp(p.id);
  const d = DEPLOYMENTS[p.id]?.find((x) => x.id === p.dep);
  if (!a || !d) return notFound(res, req, 'Deployment');
  const events = q.get('cursor') ? [] : buildEvents(a, d, true);
  send(res, req, 200, { events, next_cursor: 'end', complete: true });
});
route('GET', '/api/applications/:id/deployments/:dep/build-logs/stream', ({ res, req, p }) => {
  const a = findApp(p.id);
  const d = DEPLOYMENTS[p.id]?.find((x) => x.id === p.dep);
  if (!a || !d) return notFound(res, req, 'Deployment');
  sse(res, req, chunk(buildEvents(a, d, true), 6, d.id.slice(-6)), 'build_finished');
});
route('GET', '/api/applications/:id/build-logs/current', ({ res, req, p, q }) => {
  const a = findApp(p.id);
  if (!a) return notFound(res, req, 'Application');
  const events = q.get('cursor') ? [] : buildEvents(a, null, false);
  send(res, req, 200, { events, next_cursor: 'c-live', complete: a.status !== 'BUILDING' && a.status !== 'PUSHING_IMAGE' });
});
route('GET', '/api/applications/:id/build-logs/current/stream', ({ res, req, p }) => {
  const a = findApp(p.id);
  if (!a) return notFound(res, req, 'Application');
  sse(res, req, chunk(buildEvents(a, null, false), 4, 'cur'), 'idle');
});
route('GET', '/api/applications/:id/logs', ({ res, req, p, q }) => {
  const a = findApp(p.id);
  if (!a) return notFound(res, req, 'Application');
  if (q.get('cursor')) return send(res, req, 200, { events: [], next_cursor: null, truncated: false });
  send(res, req, 200, { events: runtimeEvents(a, q.get('container')), next_cursor: `rt-${Date.now()}`, truncated: false });
});
route('GET', '/api/applications/:id/logs/stream', ({ res, req, p, q }) => {
  const a = findApp(p.id);
  if (!a) return notFound(res, req, 'Application');
  sse(res, req, chunk(runtimeEvents(a, q.get('container')), 4, 'rt'), 'idle');
});
route('GET', '/api/applications/:id/metrics', ({ res, req, p, q }) => (findApp(p.id) ? send(res, req, 200, metrics(p.id, q.get('range'))) : notFound(res, req, 'Application')));

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, `http://${req.headers.host || 'localhost'}`);
  const path = url.pathname.length > 1 ? url.pathname.replace(/\/+$/, '') : url.pathname;
  if (req.method === 'OPTIONS') {
    res.writeHead(204, corsHeaders(req));
    res.end();
    return;
  }
  const match = routes.find((r) => r.method === req.method && r.re.test(path));
  if (!match) {
    process.stderr.write(`[fixture-gateway] UNKNOWN ${req.method} ${url.pathname}${url.search}\n`);
    send(res, req, 404, { error: `No fixture for ${req.method} ${url.pathname}` });
    return;
  }
  const values = path.match(match.re).slice(1);
  const p = Object.fromEntries(match.keys.map((k, i) => [k, decodeURIComponent(values[i])]));
  const body = ['POST', 'PUT', 'PATCH', 'DELETE'].includes(req.method) ? await readBody(req) : {};
  if (process.env.FIXTURE_VERBOSE) process.stderr.write(`[fixture-gateway] ${req.method} ${url.pathname}${url.search}\n`);
  try {
    match.handler({ req, res, p, q: url.searchParams, body });
  } catch (err) {
    process.stderr.write(`[fixture-gateway] ERROR ${req.method} ${url.pathname}: ${err.stack}\n`);
    if (!res.headersSent) send(res, req, 500, { error: 'fixture handler crashed' });
  }
});

server.listen(PORT, () => {
  process.stdout.write(`fixture-gateway listening on http://localhost:${PORT}\n`);
});
