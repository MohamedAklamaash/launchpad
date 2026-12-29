export type BuildStrategy = 'auto' | 'dockerfile' | 'buildpacks';

export interface BuildpacksCapability {
  enabled: boolean;
  languages: { id: string; label: string }[];
}

export const NO_BUILDPACKS: BuildpacksCapability = { enabled: false, languages: [] };

export function normalizeBuildpacks(raw: unknown): BuildpacksCapability {
  if (!raw || typeof raw !== 'object') return NO_BUILDPACKS;
  const { enabled, languages } = raw as { enabled?: unknown; languages?: unknown };
  if (enabled !== true || !Array.isArray(languages)) return NO_BUILDPACKS;
  const list = languages.filter(
    (l): l is { id: string; label: string } =>
      !!l && typeof (l as { id?: unknown }).id === 'string' && typeof (l as { label?: unknown }).label === 'string',
  );
  return { enabled: true, languages: list };
}

export function languageList(capability: BuildpacksCapability): string {
  return capability.languages.map((l) => l.label).join(', ');
}

export interface StrategyOption {
  value: BuildStrategy;
  label: string;
}

/** The choices offered for an app's build: none unless the platform has buildpacks on. */
export function strategyOptions(capability: BuildpacksCapability): StrategyOption[] {
  if (!capability.enabled) return [];
  return [
    { value: 'auto', label: 'Automatic (Dockerfile if there is one)' },
    { value: 'dockerfile', label: 'Dockerfile' },
    { value: 'buildpacks', label: 'Buildpacks (no Dockerfile needed)' },
  ];
}

export function strategyHint(capability: BuildpacksCapability, strategy: BuildStrategy): string {
  const languages = languageList(capability);
  if (strategy === 'dockerfile') return 'Always build the Dockerfile.';
  if (strategy === 'buildpacks') return `Ignore any Dockerfile and build ${languages} code with buildpacks.`;
  return `Build the Dockerfile when the repository has one, otherwise use buildpacks (${languages}).`;
}

/** Whether the Dockerfile path field applies to this choice. */
export function usesDockerfilePath(capability: BuildpacksCapability, strategy: BuildStrategy): boolean {
  return !(capability.enabled && strategy === 'buildpacks');
}

/** With buildpacks on, a repository without a Dockerfile is not a dead end. */
export function missingDockerfileFallsBack(capability: BuildpacksCapability, strategy: BuildStrategy): boolean {
  return capability.enabled && strategy !== 'dockerfile';
}
