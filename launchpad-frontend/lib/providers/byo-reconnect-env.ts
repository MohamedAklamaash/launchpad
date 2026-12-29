import type { ProviderIdentity } from '@/types/infrastructure';

/** A reconnect (Show setup command after onboarding) replaces the stored identity with what the
 *  script reports, so the command carries every recorded setting: dropping one would silently
 *  disconnect the registry or re-open the ingress namespace gap. Before onboarding there is nothing
 *  recorded and the script detects or defaults each of them. */
export function recordedSettings(infra: { provider_identity?: ProviderIdentity | null }, connectMode: string): string[] {
  const identity = infra.provider_identity;
  if (!identity?.cluster_uid) return [];
  const lines: string[] = [];
  const add = (name: string, value: string | boolean | undefined | null) => {
    if (value === undefined || value === null || value === '' || value === false) return;
    lines.push(`export ${name}=${value === true ? '1' : value}`);
  };
  if (connectMode === 'direct') add('LAUNCHPAD_API_SERVER', identity.server);
  add('LAUNCHPAD_NAMESPACE', identity.namespace);
  add('LAUNCHPAD_EXPOSURE', identity.exposure);
  add('LAUNCHPAD_BASE_DOMAIN', identity.base_domain);
  add('LAUNCHPAD_NODE_ADDRESS', identity.node_address);
  if (identity.ingress_class && identity.ingress_class !== 'none') add('LAUNCHPAD_INGRESS_CLASS', identity.ingress_class);
  add('LAUNCHPAD_INGRESS_NAMESPACE', identity.ingress_namespace);
  add('LAUNCHPAD_DISCOVERY', identity.discovery_scope === 'cluster');
  add('LAUNCHPAD_REGISTRY', identity.registry);
  add('LAUNCHPAD_REGISTRY_INSECURE', identity.registry_insecure);
  return lines;
}
