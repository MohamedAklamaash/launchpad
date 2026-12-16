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

/** Three sizes that fit every compute target's ladder or range; "custom" exposes the raw controls. */
export const SIZE_PRESETS = [
  { id: 'small', label: 'Small', cpu: 0.25, memory: 0.5, blurb: 'A web app or API with light traffic. The cheapest option.' },
  { id: 'medium', label: 'Medium', cpu: 1, memory: 2, blurb: 'Steady traffic, or a runtime that needs headroom (Node, JVM).' },
  { id: 'large', label: 'Large', cpu: 2, memory: 4, blurb: 'Busy services and anything that holds a lot in memory.' },
] as const;

export type SizePresetId = (typeof SIZE_PRESETS)[number]['id'] | 'custom';

export function presetFor(cpu: number, memory: number): SizePresetId {
  return SIZE_PRESETS.find((p) => p.cpu === cpu && p.memory === memory)?.id ?? 'custom';
}

export const STEPS = [
  { title: 'Repository', blurb: 'Pick the GitHub repository to deploy. Launchpad reads its Dockerfile and port for you.' },
  { title: 'Settings', blurb: 'Where it runs, how big it is, and any environment variables. Then deploy.' },
] as const;

export const GITHUB_REPO_URL = /^https:\/\/github\.com\/[^/\s]+\/[^/\s]+/i;
