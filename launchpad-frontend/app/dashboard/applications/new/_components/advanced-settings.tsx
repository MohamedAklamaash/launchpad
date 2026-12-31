'use client';

import { CommandFields } from '@/components/command-fields';
import type { CommandContext, CommandField, CommandValues } from '@/lib/build-commands';
import { RepositoryStep } from './repository-step';
import { SettingsStep } from './settings-step';

type Repo = React.ComponentProps<typeof RepositoryStep>;
type Settings = React.ComponentProps<typeof SettingsStep>;

export interface CommandsProps {
  context: CommandContext;
  values: CommandValues;
  onChange: (field: CommandField, value: string) => void;
  includeStart: boolean;
}

export default function AdvancedSettings({ repo, commands, settings }: { repo: Repo; commands: CommandsProps; settings: Settings }) {
  return (
    <div className="space-y-5">
      <RepositoryStep {...repo} showPicker={false} />
      {repo.form.project_remote_url && (
        <CommandFields idPrefix="app" context={commands.context} values={commands.values} onChange={commands.onChange} includeStart={commands.includeStart} />
      )}
      <SettingsStep {...settings} />
    </div>
  );
}
