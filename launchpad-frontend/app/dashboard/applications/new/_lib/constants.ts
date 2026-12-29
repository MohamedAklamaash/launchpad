export const STEPS = [
  { title: 'Repository', blurb: 'Pick the GitHub repository to deploy. Launchpad reads its Dockerfile and port for you.' },
  { title: 'Settings', blurb: 'Where it runs, how big it is, and any environment variables. Then deploy.' },
] as const;

export const GITHUB_REPO_URL = /^https:\/\/github\.com\/[^/\s]+\/[^/\s]+/i;
