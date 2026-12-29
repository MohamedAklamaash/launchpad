import { cloudShellScriptEnv } from './script-env';
import { MARKS } from './marks';
import type { ProviderAdapter, ScriptEnvSource } from './types';

const ID_VAR = 'LAUNCHPAD_GCP_PROJECT_ID';

/** Keyless access (workload identity federation) whenever Launchpad runs its OIDC issuer. */
function keylessEnv(infra: ScriptEnvSource): string[] {
  const issuer = infra.provider_trust?.issuer;
  return issuer ? [`export LAUNCHPAD_OIDC_ISSUER=${issuer}`] : [];
}

export const gcp: ProviderAdapter = {
  id: 'gcp',
  label: 'Google Cloud',
  blurb: 'Keyless access to one project through workload identity federation: no service account key. Cloud Run, GKE Autopilot or a Compute Engine VM.',
  accountNoun: 'GCP project',
  idLabel: 'Project ID',
  idHint: '6 to 30 characters',
  idPlaceholder: 'my-project-123',
  idError: 'Use the project ID: 6 to 30 lowercase letters, digits or hyphens, starting with a letter.',
  idPattern: /^[a-z][a-z0-9-]{4,28}[a-z0-9]$/,
  idMaxLength: 30,
  idInputMode: 'text',
  idWhere: 'Project picker at the top of the Google Cloud console: the ID, not the display name or number.',
  cloudShell: 'Google Cloud Shell',
  cloudShellUrl: 'https://shell.cloud.google.com/',
  credentialsHint: 'Google Cloud Shell, signed in to project',
  defaultRegion: 'us-central1',
  status: 'beta',
  features: { cloudFormation: false, evidencePack: true, exitExport: true, policyRefresh: true, reconnect: false },
  exports: {
    evidence: 'What Launchpad’s service account is granted in your project and what it cannot do. Live drift is not checked yet.',
    exit: 'A read-only handover archive: what Launchpad created, how to delete its service accounts, and Terraform.',
    exitContents:
      'what Launchpad created in your project, the commands that delete its service accounts, a Terraform bundle, redacted Cloud Run specs or Kubernetes manifests, and a list of GitHub webhooks to remove',
  },
  policy: {
    noun: 'role grants',
    resource: 'the role grants on launchpad-deployer',
    principal: 'Launchpad’s service account',
    denial: 'PERMISSION_DENIED',
  },
  identityFields: [
    { key: 'project_id', label: 'Project ID' },
    { key: 'project_number', label: 'Project number' },
    { key: 'service_account_email', label: 'Service account' },
  ],
  disconnect: {
    note: 'Destroy this infrastructure first, while Launchpad still has access to clean up. This command deletes the workload identity provider for this infrastructure and its impersonation binding; when no other Launchpad infrastructure uses the project it also deletes the pool and both service accounts. The Terraform state bucket, your apps and data stay.',
    script: {
      file: 'create_gcp_service_account.sh',
      env: (infra) => [
        `export LAUNCHPAD_GCP_PROJECT_ID=${infra.code}`,
        `export LAUNCHPAD_INFRA_ID=${infra.id}`,
        'export LAUNCHPAD_UNDO=1',
      ],
    },
  },
  guideUrl: 'https://github.com/MohamedAklamaash/launchpad/blob/main/docs/ONBOARDING_GCP.md',
  revokeUrl: 'https://github.com/MohamedAklamaash/launchpad/blob/main/docs/ONBOARDING_GCP.md#disconnect',
  connectedHint: 'Provisioning has started (Beta). The infrastructure page shows live progress.',
  shortLabel: 'GCP',
  mark: MARKS.gcp,
  compute: {
    cloud_run: { label: 'Cloud Run', kind: 'containers', blurb: 'Serverless containers that scale to zero when idle. The simplest way to run a web app.', recommended: true, endpointLabel: 'Service host', endpointScheme: 'https', sizing: 'managed', costs: 'estimate', databases: true },
    gke_autopilot: { label: 'GKE Autopilot', kind: 'kubernetes', blurb: 'A managed Kubernetes cluster billed per pod, not per node. For teams already running on Kubernetes.', endpointLabel: 'Load balancer IP', endpointScheme: 'http', sizing: 'managed', costs: 'estimate', databases: true },
    gce: { label: 'Compute Engine (Docker host)', kind: 'vm', blurb: 'One virtual machine running Docker behind a reverse proxy. Preview: deploys are not available yet.', endpointLabel: 'VM external IP', endpointScheme: 'http', sizing: 'machine', machineSizes: [{ id: 'e2-small', vcpu: 2, memoryGb: 2 }, { id: 'e2-medium', vcpu: 2, memoryGb: 4 }, { id: 'e2-standard-2', vcpu: 2, memoryGb: 8 }, { id: 'e2-standard-4', vcpu: 4, memoryGb: 16 }], costs: 'estimate', databases: true, preview: true },
  },
  databases: {
    postgres: { label: 'Cloud SQL for PostgreSQL', mark: MARKS.postgresql, versions: ['16', '15'], instanceClasses: ['db-f1-micro', 'db-g1-small', 'db-custom-1-3840'], storage: true },
    mysql: { label: 'Cloud SQL for MySQL', mark: MARKS.mysql, versions: ['8.0'], instanceClasses: ['db-f1-micro', 'db-g1-small', 'db-custom-1-3840'], storage: true },
    redis: { label: 'Memorystore for Redis', mark: MARKS.redis, versions: ['7.2'], instanceClasses: ['BASIC_M1', 'STANDARD_M1'], storage: false },
  },
  createExtras: () => ({}),
  onboarding: {
    script: 'create_gcp_service_account.sh',
    meta: {
      bootstrap: {
        label: 'Bootstrap script',
        description:
          'Creates a Launchpad service account in your GCP project, grants it the roles Launchpad needs there, and notifies Launchpad when ready.',
      },
      refresh: {
        label: 'Refresh roles script',
        description:
          'Re-applies the latest role grants to the Launchpad service account in your GCP project.',
      },
    },
    bootstrapEnv: (infra, token, cb) => [
      ...cloudShellScriptEnv('gcp', ID_VAR, infra, { name: 'LAUNCHPAD_ONBOARDING_TOKEN', value: token }, cb),
      ...keylessEnv(infra),
    ],
    refreshEnv: (infra, apiKey, cb) => [
      ...cloudShellScriptEnv('gcp', ID_VAR, infra, { name: 'LAUNCHPAD_API_KEY', value: apiKey }, cb),
      ...keylessEnv(infra),
    ],
  },
};
