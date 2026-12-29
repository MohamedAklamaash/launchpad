import { cloudShellScriptEnv } from './script-env';
import { MARKS } from './marks';
import type { ProviderAdapter, ScriptEnvSource } from './types';

const ID_VAR = 'LAUNCHPAD_AZURE_SUBSCRIPTION_ID';

function trustEnv(clientId: string | null | undefined): string[] {
  return clientId
    ? ['export LAUNCHPAD_AZURE_TRUST_MODE=consent', `export LAUNCHPAD_AZURE_PLATFORM_CLIENT_ID=${clientId}`]
    : [];
}

function keylessEnv(infra: ScriptEnvSource): string[] {
  return ['export LAUNCHPAD_AZURE_TRUST_MODE=web_identity', `export LAUNCHPAD_OIDC_ISSUER=${infra.provider_trust?.issuer ?? ''}`];
}

/** Keyless (federated credential) for new connections when Launchpad offers it, and for a refresh that
 * moves a client-secret connection to it. A consent connection keeps Launchpad's app. */
function usesKeyless(infra: ScriptEnvSource, refresh: boolean): boolean {
  const trust = infra.provider_trust;
  if (!trust?.issuer) return false;
  if (trust.mode === 'web_identity') return true;
  if (trust.default_mode !== 'web_identity') return false;
  return refresh ? trust.mode === 'client_secret' : true;
}

function consentClientId(infra: ScriptEnvSource): string | null {
  const identity = infra.provider_identity;
  if (identity?.trust_mode === 'consent') return identity.client_id ?? null;
  return infra.consent?.client_id ?? null;
}

export const azure: ProviderAdapter = {
  id: 'azure',
  label: 'Azure',
  blurb: 'A role on one resource group, granted to an app registration that trusts Launchpad keylessly (or to Launchpad’s app). Container Apps, AKS or an Azure VM.',
  accountNoun: 'Azure subscription',
  idLabel: 'Subscription ID',
  idHint: 'a GUID',
  idPlaceholder: '00000000-0000-0000-0000-000000000000',
  idError: 'Enter the subscription ID, a GUID like 00000000-0000-0000-0000-000000000000.',
  idPattern: /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i,
  idMaxLength: 36,
  idInputMode: 'text',
  idWhere: 'Azure portal > Subscriptions, or run az account show --query id in Cloud Shell.',
  cloudShell: 'Azure Cloud Shell',
  cloudShellUrl: 'https://shell.azure.com/',
  credentialsHint: 'Azure Cloud Shell, signed in to subscription',
  defaultRegion: 'eastus',
  status: 'beta',
  features: { cloudFormation: false, evidencePack: true, exitExport: true, policyRefresh: true, reconnect: false },
  exports: {
    evidence: 'What Launchpad’s custom role allows in your resource group and what it cannot do. Live drift is not checked yet.',
    exit: 'A read-only handover archive: what Launchpad created, how to delete its app registration and role, and Terraform.',
    exitContents:
      'what Launchpad created in your subscription, the commands that delete its app registration and custom role, a Terraform bundle, redacted container specs or Kubernetes manifests, and a list of GitHub webhooks to remove',
  },
  policy: {
    noun: 'custom role',
    resource: 'the Launchpad Deployer custom role',
    principal: 'Launchpad’s service principal',
    denial: 'AuthorizationFailed',
  },
  identityFields: [
    { key: 'tenant_id', label: 'Tenant ID' },
    { key: 'subscription_id', label: 'Subscription ID' },
    { key: 'resource_group', label: 'Resource group' },
    { key: 'client_id', label: 'Client ID' },
  ],
  disconnect: {
    note: 'Destroy this infrastructure first, while Launchpad still has access to clean up. Removing the role assignment (Launchpad’s app) or deleting the app registration (client secret) ends Launchpad’s access. The resource group and what is in it stay.',
    commands: (infra) => {
      const id = infra.provider_identity ?? {};
      const sub = id.subscription_id ?? infra.code;
      const rg = id.resource_group ?? '<resource group>';
      const role = `Launchpad Deployer ${rg} ${sub.slice(0, 8)}`;
      const scope = `/subscriptions/${sub}/resourceGroups/${rg}`;
      const access = id.trust_mode === 'consent'
        ? `az role assignment delete --assignee ${id.client_id ?? '<Launchpad app id>'} --role "${role}" \\\n  --scope ${scope}`
        : `az ad app delete --id ${id.client_id ?? '<client id>'}`;
      return [access, `az role definition delete --name "${role}" \\\n  --scope ${scope}`];
    },
  },
  trustMigration: {
    title: 'Switch to keyless trust',
    detail:
      'Re-running the Refresh role command adds a federated credential to your app registration that trusts Launchpad’s OIDC issuer for this infrastructure only. Once Launchpad confirms it can sign in that way, it forgets the client secret and the command deletes it. Same app, same role.',
    action: 'Refresh role',
    applies: (infra) => infra.provider_trust?.default_mode === 'web_identity' && infra.provider_trust.mode === 'client_secret',
  },
  guideUrl: 'https://github.com/MohamedAklamaash/launchpad/blob/main/docs/ONBOARDING_AZURE.md',
  revokeUrl: 'https://github.com/MohamedAklamaash/launchpad/blob/main/docs/ONBOARDING_AZURE.md#disconnect',
  connectedHint: 'Provisioning has started (Beta). The infrastructure page shows live progress.',
  shortLabel: 'AZ',
  mark: MARKS.azure,
  compute: {
    container_apps: { label: 'Container Apps', kind: 'containers', blurb: 'Serverless containers that scale to zero when idle. The simplest way to run a web app.', recommended: true, endpointLabel: 'Environment host', endpointScheme: 'https', sizing: 'managed', costs: 'estimate', databases: true },
    aks: { label: 'AKS', kind: 'kubernetes', blurb: 'A managed Kubernetes cluster with an ingress controller in front. For teams already running on Kubernetes.', endpointLabel: 'Ingress', endpointScheme: 'http', sizing: 'managed', costs: 'estimate', databases: true },
    azure_vm: { label: 'Azure VM (Docker host)', kind: 'vm', blurb: 'One virtual machine running Docker behind a reverse proxy. Preview: deploys are not available yet.', endpointLabel: 'VM host', endpointScheme: 'http', sizing: 'machine', machineSizes: [{ id: 'Standard_B1ms', vcpu: 1, memoryGb: 2 }, { id: 'Standard_B2s', vcpu: 2, memoryGb: 4 }, { id: 'Standard_B2ms', vcpu: 2, memoryGb: 8 }, { id: 'Standard_B4ms', vcpu: 4, memoryGb: 16 }], costs: 'estimate', databases: true, preview: true },
  },
  databases: {
    postgres: { label: 'Azure Database for PostgreSQL', mark: MARKS.postgresql, versions: ['16', '15'], instanceClasses: ['B_Standard_B1ms', 'GP_Standard_D2s_v3'], storage: true },
    mysql: { label: 'Azure Database for MySQL', mark: MARKS.mysql, versions: ['8.0.21'], instanceClasses: ['B_Standard_B1ms', 'GP_Standard_D2s_v3'], storage: true },
    redis: { label: 'Azure Cache for Redis', mark: MARKS.redis, versions: ['6'], instanceClasses: ['C0', 'C1'], storage: false },
  },
  createExtras: () => ({}),
  onboarding: {
    script: 'create_azure_service_principal.sh',
    meta: {
      bootstrap: {
        label: 'Bootstrap script',
        description:
          'Creates a Launchpad service principal with a custom role scoped to one resource group in your Azure subscription, and notifies Launchpad when ready.',
      },
      refresh: {
        label: 'Refresh role script',
        description:
          'Re-applies the latest custom role definition to the Launchpad service principal. Re-run this if deployments fail with an authorization error.',
      },
    },
    consent: {
      title: 'Grant admin consent',
      description:
        'Launchpad connects through its own Azure app, so no secret is created or stored for your tenant. A tenant admin approves the app once; the command below then gives it a role on one resource group only.',
      action: 'Open the consent page',
      granted: 'Consent granted. Run the command below.',
    },
    bootstrapEnv: (infra, token, cb) => [
      ...cloudShellScriptEnv('azure', ID_VAR, infra, { name: 'LAUNCHPAD_ONBOARDING_TOKEN', value: token }, cb),
      ...(usesKeyless(infra, false) ? keylessEnv(infra) : trustEnv(consentClientId(infra))),
    ],
    refreshEnv: (infra, apiKey, cb) => [
      ...cloudShellScriptEnv('azure', ID_VAR, infra, { name: 'LAUNCHPAD_API_KEY', value: apiKey }, cb),
      ...(usesKeyless(infra, true)
        ? keylessEnv(infra)
        : trustEnv(infra.provider_identity?.trust_mode === 'consent' ? infra.provider_identity.client_id : null)),
    ],
  },
};
