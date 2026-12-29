'use client';

import { useCallback, useEffect, useState } from 'react';
import { ExternalLink, GitPullRequest, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { StatusBadge } from '@/components/ui/status-badge';
import { applicationApi } from '@/lib/api/applications';
import { remainingLabel } from '@/lib/ttl';
import {
  capDraftIsValid,
  droppedEnvsText,
  previewCostCopy,
  previewExpiryText,
  pullRequestLabel,
} from '@/lib/pr-previews';
import type { Application, PrPreview } from '@/types/application';

interface Props {
  app: Application;
  appId: string;
  canEdit: boolean;
  onChanged: () => void;
}

const REFRESH_MS = 10000;

function errorText(e: unknown, fallback: string): string {
  return (e as { response?: { data?: { error?: string } } }).response?.data?.error || fallback;
}

export function PreviewsPanel({ app, appId, canEdit, onChanged }: Props) {
  const [previews, setPreviews] = useState<PrPreview[]>([]);
  const [cap, setCap] = useState(String(app.preview_max_concurrent));
  const [saving, setSaving] = useState(false);
  const [now, setNow] = useState(() => Date.now());

  const load = useCallback(async () => {
    try {
      setPreviews(await applicationApi.listPreviews(appId));
      setNow(Date.now());
    } catch {
      setPreviews([]);
    }
  }, [appId]);

  useEffect(() => {
    if (!app.preview_deployments) return;
    void load();
    const timer = setInterval(() => {
      if (!document.hidden) void load();
    }, REFRESH_MS);
    return () => clearInterval(timer);
  }, [app.preview_deployments, load]);

  const save = async (payload: { preview_deployments?: boolean; preview_max_concurrent?: number }, done: string) => {
    setSaving(true);
    try {
      await applicationApi.update(appId, payload);
      toast.success(done);
      onChanged();
    } catch (e) {
      toast.error(errorText(e, 'Could not change preview settings'));
    } finally {
      setSaving(false);
    }
  };

  const remove = async (preview: PrPreview) => {
    try {
      await applicationApi.deletePreview(appId, preview.application_id);
      toast.success(`Preview of #${preview.pr_number} is being removed`);
      void load();
    } catch (e) {
      toast.error(errorText(e, 'Could not delete the preview'));
    }
  };

  const capNumber = Number(cap);
  const capChanged = capDraftIsValid(capNumber) && capNumber !== app.preview_max_concurrent;

  return (
    <section id="previews" className="scroll-mt-20 rounded-lg border border-border bg-card p-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
        <div className="flex min-w-0 items-start gap-3">
          <GitPullRequest className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <div className="min-w-0">
            <h2 className="text-sm font-medium text-foreground">Pull request previews</h2>
            <p className="mt-0.5 text-xs text-muted-foreground">
              A separate running copy for each open pull request, in your cloud account.
            </p>
          </div>
        </div>
        {canEdit && (
          <Button
            variant={app.preview_deployments ? 'outline' : 'default'}
            size="sm"
            className="shrink-0 self-start"
            disabled={saving}
            onClick={() =>
              save(
                { preview_deployments: !app.preview_deployments },
                app.preview_deployments ? 'Previews turned off. Existing previews are removed shortly.' : 'Previews turned on',
              )
            }
          >
            {app.preview_deployments ? 'Turn off previews' : 'Turn on previews'}
          </Button>
        )}
      </div>

      <Notice tone="warning" title="Previews cost money" className="mt-3">
        {previewCostCopy(app.preview_max_concurrent)}
      </Notice>

      {app.preview_deployments && (
        <div className="mt-4 space-y-4">
          <p className="text-xs text-muted-foreground">
            Add the <span className="font-medium text-foreground">Pull requests</span> event to this application&apos;s GitHub
            webhook; without it no preview is ever created.
          </p>

          {canEdit && (
            <div className="flex items-end gap-2">
              <label className="space-y-1 text-xs font-medium text-foreground/90">
                Most previews at once
                <Input
                  type="number"
                  min={1}
                  max={10}
                  value={cap}
                  onChange={(e) => setCap(e.target.value)}
                  className="w-24"
                  aria-invalid={!capDraftIsValid(capNumber)}
                />
              </label>
              <Button
                variant="outline"
                size="sm"
                disabled={saving || !capChanged}
                onClick={() => save({ preview_max_concurrent: capNumber }, 'Preview limit saved')}
              >
                Save limit
              </Button>
            </div>
          )}

          {previews.length === 0 ? (
            <p className="text-xs text-muted-foreground" data-testid="previews-empty">
              No open previews. Open a pull request from a branch of this repository to create one.
            </p>
          ) : (
            <ul className="divide-y divide-border rounded-md border border-border" data-testid="previews-list">
              {previews.map((p) => (
                <PreviewRow key={p.application_id} preview={p} now={now} canEdit={canEdit} onDelete={() => remove(p)} />
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}

function PreviewRow({ preview, now, canEdit, onDelete }: { preview: PrPreview; now: number; canEdit: boolean; onDelete: () => void }) {
  const dropped = droppedEnvsText(preview.dropped_env_keys);
  return (
    <li className="flex flex-col gap-2 px-3 py-2.5 sm:flex-row sm:items-center sm:justify-between">
      <div className="min-w-0 space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <a
            href={preview.pr_url}
            target="_blank"
            rel="noreferrer"
            className="truncate text-sm font-medium text-foreground hover:underline"
          >
            {pullRequestLabel(preview.pr_number, preview.pr_title)}
          </a>
          <StatusBadge status={preview.status} />
        </div>
        <p className="text-xs text-muted-foreground">{previewExpiryText(remainingLabel(preview.expires_at, now))}</p>
        {preview.error_message && <p className="text-xs text-destructive">{preview.error_message}</p>}
        {dropped && <p className="text-xs text-muted-foreground">{dropped}</p>}
      </div>
      <div className="flex shrink-0 items-center gap-2">
        {preview.url && (
          <a
            href={preview.url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 text-xs text-brand hover:underline"
          >
            Open <ExternalLink className="size-3" aria-hidden="true" />
          </a>
        )}
        {canEdit && (
          <Button variant="outline" size="sm" onClick={onDelete} aria-label={`Delete preview of pull request ${preview.pr_number}`}>
            <Trash2 className="size-3" aria-hidden="true" /> Delete preview
          </Button>
        )}
      </div>
    </li>
  );
}
