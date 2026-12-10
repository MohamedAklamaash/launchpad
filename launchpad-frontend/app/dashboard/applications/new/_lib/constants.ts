export const CPU_MEMORY_MAP: Record<number, number[]> = {
  0.25: [0.5, 1, 2],
  0.5: [1, 2, 3, 4],
  1: [2, 3, 4, 5, 6, 7, 8],
  2: [4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16],
  4: [8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30],
};

export const EKS_CPU_MIN = 0.25;
export const EKS_CPU_MAX = 16;
export const EKS_MEMORY_MIN = 0.5;
export const EKS_MEMORY_MAX = 64;

export const STEPS = [
  { title: 'General', blurb: 'Name your app and pick the AWS account it runs in.' },
  { title: 'Repository', blurb: 'Point Launchpad at your GitHub repository and say how to build it.' },
  { title: 'Resources', blurb: 'Size the container the app runs in.' },
  { title: 'Environment', blurb: 'Add environment variables, review, and deploy.' },
] as const;

export const GITHUB_REPO_URL = /^(https:\/\/github\.com\/|git@github\.com:)[^/\s]+\/[^/\s]+/i;
