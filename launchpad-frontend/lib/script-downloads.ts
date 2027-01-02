export const REMOVAL_SCRIPTS = [
  'delete_aws_role.sh',
  'delete_gcp_launchpad.sh',
  'delete_azure_launchpad.sh',
  'delete_k8s_service_account.sh',
] as const;

const INVOCATION = new RegExp(`\\bbash\\s+(${REMOVAL_SCRIPTS.map((s) => s.replace('.', '\\.')).join('|')})(?![\\w.-])`, 'g');

export function withScriptDownloads(command: string, baseUrl: string | null): string {
  if (baseUrl === null) return command;
  const base = baseUrl.replace(/\/+$/, '');
  const names = [...new Set([...command.matchAll(INVOCATION)].map((m) => m[1]))];
  const downloads = names
    .filter((name) => !command.includes(`-o ${name}`))
    .map((name) => `curl -fsSL ${base}/${name} -o ${name} && `);
  return downloads.join('') + command;
}
