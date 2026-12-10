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
                <span className="text-xs text-muted-foreground">{Object.keys(app.envs).length} variables</span>
              )}
              {canEditEnvs && !app.infrastructure_exited && (
                <button onClick={onStartEdit}
                  className="flex items-center gap-1 rounded-sm text-xs text-muted-foreground transition-colors hover:text-foreground">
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
        <div className="max-h-80 space-y-1.5 overflow-y-auto pr-1 font-mono">
          {Object.entries(app.envs).map(([key, value]) => {
            const revealed = revealedEnvs.has(key);
            const masked = maskEnvValue(value);
            return (
              <div key={key} className="flex items-center gap-2 text-xs">
                <span className="shrink-0 text-brand">{key}</span>
                <span className="text-muted-foreground">=</span>
                <span className="flex-1 break-all text-foreground">{revealed ? value : masked}</span>
                <button
                  type="button"
                  onClick={() => setRevealedEnvs(prev => {
                    const next = new Set(prev);
                    if (revealed) next.delete(key);
                    else next.add(key);
                    return next;
                  })}
                  className={cn('ml-1 shrink-0', FOCUS_ICON)}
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
