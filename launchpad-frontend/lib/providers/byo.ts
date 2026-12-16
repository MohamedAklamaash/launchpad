import { MARKS } from './marks';
import type { ConnectModes, ProviderAdapter, ScriptEnvSource } from './types';

const GUIDE = 'https://github.com/MohamedAklamaash/launchpad/blob/main/docs/ONBOARDING_KUBERNETES.md';

const CONNECT_MODES: ConnectModes = {
  question: 'Is your cluster reachable from the internet?',
  default: 'direct',
  options: [
    {
      id: 'direct',
      label: 'Yes, Launchpad can reach my API server',
      description: 'A public endpoint, or an address Launchpad reaches over your VPN or tunnel. Launchpad dials it over HTTPS and keeps the ServiceAccount token encrypted.',
      needs: 'Your API server must be reachable from the internet with a certificate valid for that address. Launchpad refuses private, loopback and link-local addresses.',
    },
    {
      id: 'agent',
      label: 'No, it is private or on-prem',
      description: 'Nothing dials in. The script installs a small agent in your Launchpad namespace that connects out to Launchpad over HTTPS and runs signed commands. No token leaves the cluster.',
      needs: 'Outbound HTTPS from your cluster to Launchpad. The agent runs as the same ServiceAccount and opens no port.',
    },
  ],
};

function connectModeOf(infra: ScriptEnvSource, requested?: string): string {
  const recorded = infra.provider_identity?.connect_mode;
  const mode = requested ?? recorded ?? CONNECT_MODES.default;
  return CONNECT_MODES.options.some((o) => o.id === mode) ? mode : CONNECT_MODES.default;
}

function scriptEnv(
  infra: ScriptEnvSource,
  credential: { name: 'LAUNCHPAD_ONBOARDING_TOKEN' | 'LAUNCHPAD_API_KEY'; value: string },
  callbackUrl: string,
  withRegistry: boolean,
  connectMode: string,
): string[] {
  const lines = [
    `export LAUNCHPAD_INFRA_ID=${infra.id}`,
    `export LAUNCHPAD_CALLBACK_URL=${callbackUrl}`,
    `export ${credential.name}=${credential.value}`,
    'export LAUNCHPAD_PROVIDER=byo',
    `export LAUNCHPAD_CLUSTER_ID=${infra.code}`,
    `export LAUNCHPAD_COMPUTE_TYPE=${infra.compute_type}`,
    `export LAUNCHPAD_CONNECT_MODE=${connectMode}`,
  ];
  if (infra.is_mock) {
    lines.push('export LAUNCHPAD_MOCK=1');
  } else if (withRegistry) {
    lines.push(
      '# Your registry (images are pushed here and pulled by the cluster); the script asks for its password',
      'export LAUNCHPAD_REGISTRY=ghcr.io/YOUR_ORG/launchpad',
      'export LAUNCHPAD_REGISTRY_USERNAME=YOUR_REGISTRY_USER',
    );
  }
  return lines;
}

export const byo: ProviderAdapter = {
  id: 'byo',
  label: 'Your Kubernetes cluster',
  blurb: 'A cluster you already run. One namespace, a ServiceAccount scoped to it, your ingress controller and registry.',
  accountNoun: 'Kubernetes cluster',
  idLabel: 'Cluster name',
  idHint: 'A short name for this cluster',
  idPlaceholder: 'prod-eu',
  idError: 'Use lowercase letters, digits and hyphens (at most 63), starting and ending with a letter or digit.',
  idPattern: /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/,
  idMaxLength: 63,
  idInputMode: 'text',
  idWhere: 'Any name you like; it only labels the cluster in Launchpad.',
  cloudShell: 'Your terminal',
  credentialsHint: 'a terminal where kubectl is signed in, as a cluster admin, to cluster',
  defaultRegion: '',
  previewByDefault: true,
  features: { cloudFormation: false, evidencePack: false, exitExport: false, policyRefresh: true },
  exports: {
    evidence: 'Not available for a cluster you bring yet.',
    exit: 'Not available for a cluster you bring yet: your apps already run in your namespace.',
    exitContents: 'nothing yet',
  },
  policy: {
    noun: 'Role',
    resource: 'the launchpad-deployer Role in your namespace',
    principal: 'Launchpad’s ServiceAccount',
    denial: 'Forbidden',
  },
  identityFields: [
    { key: 'connect_mode', label: 'Connection' },
    { key: 'server', label: 'API server' },
    { key: 'namespace', label: 'Namespace' },
    { key: 'service_account', label: 'ServiceAccount' },
    { key: 'ingress_class', label: 'Ingress class' },
    { key: 'registry', label: 'Registry' },
  ],
  disconnect: {
    note: 'Delete your apps here first if you want them removed. Deleting the ServiceAccount revokes Launchpad’s access at once (in agent mode it also stops the agent); the namespace and anything left in it stay yours.',
    commands: (infra) => {
      const ns = infra.provider_identity?.namespace ?? 'launchpad';
      return [
        `kubectl -n ${ns} delete rolebinding,role launchpad-deployer`,
        `kubectl -n ${ns} delete secret launchpad-deployer-token launchpad-registry --ignore-not-found`,
        `kubectl -n ${ns} delete serviceaccount launchpad-deployer`,
      ];
    },
  },
  guideUrl: GUIDE,
  revokeUrl: `${GUIDE}#undo`,
  connectedHint: 'Launchpad is now checking the cluster: in direct mode it dials your API server with the new token; in agent mode it waits for the agent to check in, then verifies the Role through it. The infrastructure page shows the result and names the failing layer if something is off (DNS, TLS, firewall, authentication or RBAC).',
  nextSteps: [
    'You run one script where kubectl reaches your cluster. It creates a namespace and a ServiceAccount limited to it, then Launchpad checks the connection on its own. For a private or on-prem cluster, pick agent mode: the script also installs a small agent that dials out, and nothing needs to reach your API server.',
    'Your apps run in that namespace on capacity you already have, behind your ingress controller. Nothing else in the cluster changes.',
  ],
  shortLabel: 'K8s',
  mark: MARKS.kubernetes,
  compute: {
    byo_k8s: {
      label: 'Kubernetes (your cluster)',
      kind: 'kubernetes',
      blurb: 'Your apps run in one namespace of a cluster you already have, behind your ingress controller. Nothing else in the cluster changes.',
      recommended: true,
      endpointLabel: 'Ingress address',
      endpointScheme: 'http',
      sizing: 'range',
      costs: 'estimate',
      databases: false,
      preview: true,
    },
  },
  databases: {},
  createExtras: () => ({}),
  onboarding: {
    script: 'create_k8s_service_account.sh',
    meta: {
      bootstrap: {
        label: 'Connect script',
        description:
          'Creates a namespace, a ServiceAccount with a Role limited to it, and a token, then sends the API server, its CA and the token to Launchpad.',
      },
      refresh: {
        label: 'Refresh Role script',
        description: 'Re-applies the latest Launchpad Role in your namespace. It does not send a new token.',
      },
    },
    connectModes: CONNECT_MODES,
    bootstrapEnv: (infra, token, cb, options) =>
      scriptEnv(infra, { name: 'LAUNCHPAD_ONBOARDING_TOKEN', value: token }, cb, true, connectModeOf(infra, options?.connectMode)),
    refreshEnv: (infra, apiKey, cb) =>
      scriptEnv(infra, { name: 'LAUNCHPAD_API_KEY', value: apiKey }, cb, false, connectModeOf(infra)),
  },
};
