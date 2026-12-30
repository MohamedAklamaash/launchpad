'use client';

import { RepositoryStep } from './repository-step';
import { SettingsStep } from './settings-step';

type Repo = React.ComponentProps<typeof RepositoryStep>;
type Settings = React.ComponentProps<typeof SettingsStep>;

/**
 * Everything the one-click deploy decides for you, in the order it is usually changed: the build
 * fields from the repository step (branch, port, build with, Dockerfile, build context), then
 * kind, size, variables, database and previews. Loaded on first open, so the first screen stays small.
 */
export default function AdvancedSettings({ repo, settings }: { repo: Repo; settings: Settings }) {
  return (
    <div className="space-y-5">
      <RepositoryStep {...repo} showPicker={false} />
      <SettingsStep {...settings} />
    </div>
  );
}
