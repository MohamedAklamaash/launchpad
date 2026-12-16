'use client';

import { useState } from 'react';
import { Input } from '@/components/ui/input';
import { Field, fieldErrorId, fieldHintId } from '@/components/ui/field';
import { Notice } from '@/components/ui/notice';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import type { GithubRepository, GithubRepositoryInfo } from '@/lib/api/github';
import { NewApplicationForm, SetFormField } from '../_lib/types';
import { RepoPicker } from './repo-picker';

export type Inspection =
  | { state: 'idle' }
  | { state: 'loading' }
  | { state: 'done'; info: GithubRepositoryInfo }
  | { state: 'failed'; message: string };

interface Props {
  form: NewApplicationForm;
  set: SetFormField;
  urlInvalid: boolean;
  portInvalid: boolean;
  inspection: Inspection;
  onPickRepo: (repo: GithubRepository) => void;
  onUrlChange: (url: string) => void;
  onBranchBlur: () => void;
}

function DetectedLine({ inspection, dockerfilePath, port }: { inspection: Inspection; dockerfilePath: string; port: number }) {
  if (inspection.state === 'loading') return <p className="text-xs text-muted-foreground">Reading the repository…</p>;
  if (inspection.state === 'failed') return <p className="text-xs text-warning">{inspection.message}</p>;
  if (inspection.state !== 'done') return null;
  const { info } = inspection;
  if (info.dockerfiles.length === 0) {
    return (
      <Notice tone="warning" title="No Dockerfile found at the root or one level down">
        Launchpad builds with Docker. Add a Dockerfile to the repository, or set its path below if it lives deeper.
      </Notice>
    );
  }
  return (
    <p className="text-xs text-muted-foreground">
      <span className="font-medium text-success">Detected</span> a Dockerfile at <span className="font-mono text-foreground">{dockerfilePath}</span>
      {info.port ? (
        <>, listening on port <span className="font-mono text-foreground">{port}</span></>
      ) : (
        <>; it does not say which port it listens on, so check the port below</>
      )}
      {info.dockerfiles.length > 1 && <> ({info.dockerfiles.length} Dockerfiles in this repository; pick the right one below)</>}.
    </p>
  );
}

export function RepositoryStep({ form, set, urlInvalid, portInvalid, inspection, onPickRepo, onUrlChange, onBranchBlur }: Props) {
  const [pickerReason, setPickerReason] = useState<string | null>(null);
  const [manual, setManual] = useState(false);
  const showUrl = manual || pickerReason !== null;
  const dockerfiles = inspection.state === 'done' ? inspection.info.dockerfiles : [];

  return (
    <div className="space-y-5">
      {pickerReason === null && (
        <RepoPicker selected={form.project_remote_url || null} onSelect={onPickRepo} onUnavailable={setPickerReason} />
      )}
      {pickerReason !== null && (
        <Notice tone="info" title="Your GitHub repositories could not be listed">
          {pickerReason} You can still paste the repository URL.
        </Notice>
      )}

      {showUrl ? (
        <Field id="app-github-url" label="GitHub URL" hint="https://github.com/owner/repo"
          error={urlInvalid ? 'Enter a GitHub repository URL.' : undefined} fix={urlInvalid ? 'It looks like https://github.com/owner/repo.' : undefined}>
          <Input id="app-github-url" value={form.project_remote_url} onChange={(e) => onUrlChange(e.target.value)}
            placeholder="https://github.com/owner/repo" className="font-mono"
            aria-invalid={urlInvalid || undefined} aria-describedby={urlInvalid ? fieldErrorId('app-github-url') : fieldHintId('app-github-url')} />
        </Field>
      ) : (
        <p className="text-xs text-muted-foreground">
          {form.project_remote_url ? (
            <>Selected <span className="font-mono text-foreground">{form.project_remote_url.replace(/^https:\/\/github\.com\//i, '')}</span>. </>
          ) : null}
          <button type="button" onClick={() => setManual(true)} className="rounded-sm font-medium text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
            Paste a URL instead
          </button>
        </p>
      )}

      {form.project_remote_url && (
        <div className="space-y-4">
          <DetectedLine inspection={inspection} dockerfilePath={form.dockerfile_path} port={form.port} />
          <div className="grid gap-4 sm:grid-cols-2">
            <Field id="app-branch" label="Branch" hint="Deploys build this branch">
              <Input id="app-branch" value={form.project_branch} onChange={(e) => set('project_branch', e.target.value)} onBlur={onBranchBlur} className="font-mono" aria-describedby={fieldHintId('app-branch')} />
            </Field>
            <Field id="app-port" label="Port" hint="What the container listens on" error={portInvalid ? 'Use a port from 1024 to 65535.' : undefined}>
              <Input id="app-port" type="number" value={Number.isNaN(form.port) ? '' : form.port}
                onChange={(e) => set('port', e.target.value === '' ? NaN : parseInt(e.target.value, 10))}
                min={1024} max={65535} className="font-mono"
                aria-invalid={portInvalid || undefined} aria-describedby={portInvalid ? fieldErrorId('app-port') : fieldHintId('app-port')} />
            </Field>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field id="app-dockerfile" label="Dockerfile" hint="Path from the repository root">
              {dockerfiles.length > 1 ? (
                <Select value={form.dockerfile_path} onValueChange={(v) => v && set('dockerfile_path', v)}>
                  <SelectTrigger id="app-dockerfile" className="w-full font-mono"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {dockerfiles.map((d) => (
                      <SelectItem key={d} value={d} className="font-mono">{d}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              ) : (
                <Input id="app-dockerfile" value={form.dockerfile_path} onChange={(e) => set('dockerfile_path', e.target.value)} className="font-mono" aria-describedby={fieldHintId('app-dockerfile')} />
              )}
            </Field>
            <Field id="app-build-context" label="Build context" optional hint="Blank uses the repository root">
              <Input id="app-build-context" value={form.build_context} onChange={(e) => set('build_context', e.target.value)}
                placeholder="services/api/" className="font-mono" aria-describedby={fieldHintId('app-build-context')} />
            </Field>
          </div>
        </div>
      )}
    </div>
  );
}
