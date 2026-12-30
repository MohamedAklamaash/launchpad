'use client';

import { Dispatch, SetStateAction } from 'react';
import { Eye, EyeOff, Pencil } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { EnvEditor } from '@/components/env-editor';
import { cn } from '@/lib/utils';
import { Application } from '@/types/application';
import { FOCUS_ICON } from '../_lib/constants';
import { maskEnvValue } from '../_lib/mask-env';
import { Panel } from './panel';

interface Props {
  app: Application;
  canEditEnvs: boolean;
  editingEnvs: boolean;
  savingEnvs: boolean;
  envRows: [string, string][];
  setEnvRows: Dispatch<SetStateAction<[string, string][]>>;
  revealedEnvs: Set<string>;
  setRevealedEnvs: Dispatch<SetStateAction<Set<string>>>;
  onStartEdit: () => void;
  onCancel: () => void;
  onSave: () => void;
}

export function EnvVarsPanel({
  app,
  canEditEnvs,
  editingEnvs,
  savingEnvs,
  envRows,
  setEnvRows,
  revealedEnvs,
  setRevealedEnvs,
  onStartEdit,
  onCancel,
  onSave,
}: Props) {
  return (
    <Panel
      id="env-vars"
      title="Environment variables"
      aside={
        <div className="flex items-center gap-3">
          {editingEnvs ? (
            <>
              <button onClick={() => onCancel()} disabled={savingEnvs}
                className="rounded-sm text-xs text-muted-foreground transition-colors hover:text-foreground disabled:opacity-40">
                Cancel
              </button>
              <Button size="sm" onClick={onSave} disabled={savingEnvs}>
                {savingEnvs ? 'Saving…' : 'Save'}
              </Button>
            </>
          ) : (
            <>
              {app.envs && Object.keys(app.envs).length > 0 && (
                <span className="data tabular text-muted-foreground">{Object.keys(app.envs).length} variables</span>
              )}
              {canEditEnvs && !app.infrastructure_exited && (
                <button onClick={onStartEdit}
                  className="flex items-center gap-1 rounded-sm text-xs text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/60">
                  <Pencil className="size-3" /> Edit
                </button>
              )}
            </>
          )}
        </div>
      }
    >
      {editingEnvs ? (
        <EnvEditor envs={envRows} onChange={setEnvRows} hideTitle />
      ) : app.envs && Object.keys(app.envs).length > 0 ? (
        <div className="max-h-80 divide-y divide-border overflow-y-auto rounded-md border border-border bg-surface-1">
          {Object.entries(app.envs).map(([key, value]) => {
            const revealed = revealedEnvs.has(key);
            const masked = maskEnvValue(value);
            return (
              <div key={key} className="data flex items-center gap-2 px-3 py-1.5">
                <span className="shrink-0 font-medium text-foreground">{key}</span>
                <span className="text-faint">=</span>
                <span className="min-w-0 flex-1 break-all text-muted-foreground">{revealed ? value : masked}</span>
                <button
                  type="button"
                  onClick={() => setRevealedEnvs(prev => {
                    const next = new Set(prev);
                    if (revealed) next.delete(key);
                    else next.add(key);
                    return next;
                  })}
                  className={cn('ml-1 shrink-0 p-1', FOCUS_ICON)}
                  aria-label={`${revealed ? 'Hide' : 'Reveal'} ${key}`}
                >
                  {revealed ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
                </button>
              </div>
            );
          })}
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">No environment variables yet. Use Edit to add some.</p>
      )}
    </Panel>
  );
}
