import { cloudShellScriptEnv } from './script-env';
import type { ProviderAdapter } from './types';

const ID_VAR = 'LAUNCHPAD_AZURE_SUBSCRIPTION_ID';

export const azure: ProviderAdapter = {
  id: 'azure',
  label: 'Azure',
  blurb: 'A service principal scoped to one resource group. Container Apps, AKS or an Azure VM.',
  accountNoun: 'Azure subscription',
  idLabel: 'Subscription ID',
  idHint: 'a GUID',
  idPlaceholder: '00000000-0000-0000-0000-000000000000',
  idError: 'Enter the subscription ID, a GUID like 00000000-0000-0000-0000-000000000000.',
  idPattern: /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i,
  idMaxLength: 36,
  idInputMode: 'text',
  cloudShell: 'Azure Cloud Shell',
  credentialsHint: 'Azure Cloud Shell, signed in to subscription',
  defaultRegion: 'eastus',
  previewByDefault: true,
  features: { cloudFormation: false, evidencePack: true, exitExport: true, policyRefresh: true },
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
    note: 'Destroy this infrastructure first, while Launchpad still has access to clean up. Deleting the app registration also deletes its service principal, secret and role assignment. The resource group and what is in it stay.',
    commands: (infra) => {
      const id = infra.provider_identity ?? {};
      const sub = id.subscription_id ?? infra.code;
      const rg = id.resource_group ?? '<resource group>';
      return [
        `az ad app delete --id ${id.client_id ?? '<client id>'}`,
        `az role definition delete --name "Launchpad Deployer ${rg} ${sub.slice(0, 8)}" \\\n  --scope /subscriptions/${sub}/resourceGroups/${rg}`,
      ];
    },
  },
  guideUrl: 'https://github.com/MohamedAklamaash/launchpad/blob/main/docs/ONBOARDING_AZURE.md',
  revokeUrl: 'https://github.com/MohamedAklamaash/launchpad/blob/main/docs/ONBOARDING_AZURE.md#disconnect',
  connectedHint: 'Simulated provisioning has started (Preview). The infrastructure page shows live progress.',
  shortLabel: 'AZ',
  mark: { fill: '#0067b8', ink: '#ffffff' },
  compute: {
    container_apps: { label: 'Container Apps', kind: 'containers', blurb: 'Serverless containers on Azure Container Apps', endpointLabel: 'Environment host', endpointScheme: 'https', sizing: 'range', costs: 'estimate', databases: true },
    aks: { label: 'AKS', kind: 'kubernetes', blurb: 'AKS cluster', endpointLabel: 'Ingress', endpointScheme: 'http', sizing: 'range', costs: 'estimate', databases: true },
    azure_vm: { label: 'Azure VM (Docker host)', kind: 'vm', blurb: 'One Azure VM running Docker behind Caddy', endpointLabel: 'VM host', endpointScheme: 'http', sizing: 'range', costs: 'estimate', databases: true, preview: true },
  },
  databases: {
    postgres: { label: 'Azure Database for PostgreSQL', versions: ['16', '15'], instanceClasses: ['B_Standard_B1ms', 'GP_Standard_D2s_v3'], storage: true },
    mysql: { label: 'Azure Database for MySQL', versions: ['8.0.21'], instanceClasses: ['B_Standard_B1ms', 'GP_Standard_D2s_v3'], storage: true },
    redis: { label: 'Azure Cache for Redis', versions: ['6'], instanceClasses: ['C0', 'C1'], storage: false },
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
    bootstrapEnv: (infra, token, cb) =>
      cloudShellScriptEnv('azure', ID_VAR, infra, { name: 'LAUNCHPAD_ONBOARDING_TOKEN', value: token }, cb),
    refreshEnv: (infra, apiKey, cb) =>
      cloudShellScriptEnv('azure', ID_VAR, infra, { name: 'LAUNCHPAD_API_KEY', value: apiKey }, cb),
  },
};
