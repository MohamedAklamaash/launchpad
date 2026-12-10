'use client';

import { EnvEditor } from '@/components/env-editor';
import { NewApplicationForm } from '../_lib/types';

interface Props {
  form: NewApplicationForm;
  infraName?: string;
  envVars: Array<{ key: string; value: string }>;
  onEnvVarsChange: (envVars: Array<{ key: string; value: string }>) => void;
}

export function EnvironmentStep({ form, infraName, envVars, onEnvVarsChange }: Props) {
  return (
    <div className="space-y-4">
      <EnvEditor envs={envVars.map(({ key, value }) => [key, value] as [string, string])} onChange={(rows) => onEnvVarsChange(rows.map(([key, value]) => ({ key, value })))} />
      <div className="rounded-lg border border-border bg-surface-1 divide-y divide-border">
        {[
          { label: 'App', value: form.name || 'Not set' },
          { label: 'Infrastructure', value: infraName ?? 'Not set' },
          { label: 'Repository', value: form.project_remote_url || 'Not set' },
          { label: 'Branch', value: form.project_branch },
          { label: 'Compute', value: `${form.alloted_cpu} vCPU · ${form.alloted_memory} GB · :${form.port}` },
        ].map(({ label, value }) => (
          <div key={label} className="flex items-center justify-between gap-4 px-4 py-2.5">
            <span className="shrink-0 text-xs text-muted-foreground">{label}</span>
            <span className="truncate font-mono text-xs text-foreground">{value}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
