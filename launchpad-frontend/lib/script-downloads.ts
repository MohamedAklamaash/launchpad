/**
 * The removal scripts a customer is told to run (`bash delete_k8s_service_account.sh ...`) are not on
 * their machine. This puts a download of each one the command names in front of it, to a file and
 * not `curl | bash`, so it can be read before it runs. Only these scripts are ever fetched.
 */
export const REMOVAL_SCRIPTS = [
  'delete_aws_role.sh',
  'delete_gcp_launchpad.sh',
  'delete_azure_launchpad.sh',
  'delete_k8s_service_account.sh',
] as const;

const INVOCATION = new RegExp(`\\bbash\\s+(${REMOVAL_SCRIPTS.map((s) => s.replace('.', '\\.')).join('|')})(?![\\w.-])`, 'g');

/** `baseUrl` is the pinned raw URL of the app_scripts directory, or null when running from a checkout. */
export function withScriptDownloads(command: string, baseUrl: string | null): string {
  if (baseUrl === null) return command;
  const base = baseUrl.replace(/\/+$/, '');
  const names = [...new Set([...command.matchAll(INVOCATION)].map((m) => m[1]))];
  const downloads = names
    .filter((name) => !command.includes(`-o ${name}`))
    .map((name) => `curl -fsSL ${base}/${name} -o ${name} && `);
  return downloads.join('') + command;
}
