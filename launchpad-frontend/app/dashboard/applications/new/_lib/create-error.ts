const FIELD_LABELS: Record<string, string> = {
  infrastructure_id: 'Infrastructure',
  name: 'App name',
  project_remote_url: 'GitHub URL',
  project_branch: 'Branch',
  dockerfile_path: 'Dockerfile',
  build_context: 'Build context',
  port: 'Port',
  alloted_cpu: 'CPU',
  alloted_memory: 'Memory',
  envs: 'Environment variables',
};

export function readableCreateError(message: string): string {
  const match = /^([a-z_]+): ([\s\S]+)$/.exec(message);
  const label = match && FIELD_LABELS[match[1]];
  return label ? `${label}: ${match[2]}` : message;
}
