'use client';

import { useState } from 'react';
import { Input } from '@/components/ui/input';
import { Field, fieldErrorId, fieldHintId } from '@/components/ui/field';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { sourcesApi } from '@/lib/api/sources';
import { APP_PORT_ERROR, MAX_APP_PORT, MIN_APP_PORT } from '@/lib/app-port';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import type { GithubRepository, GithubRepositoryInfo } from '@/lib/api/github';
import {
  languageList,
  missingDockerfileFallsBack,
  strategyHint,
  strategyOptions,
  usesDockerfilePath,
  type BuildpacksCapability,
} from '@/lib/build-strategy';
import { NewApplicationForm, SetFormField } from '../_lib/types';
import { RECONNECT_CODES, repoUrlPlaceholder, shortRepoName, type SourceProviderCap } from '@/lib/source-providers';
import { SourceMark } from '@/components/source-mark';
import { cn } from '@/lib/utils';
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
  showPort?: boolean;
  /** False when the picker and the detected summary live elsewhere (the one-screen deploy keeps only the build fields here). */
  showPicker?: boolean;
  inspection: Inspection;
  buildpacks: BuildpacksCapability;
  sourceProviders: SourceProviderCap[];
  sourceProvider: string;
  onSourceProviderChange: (id: string) => void;
  onPickRepo: (repo: GithubRepository) => void;
  onUrlChange: (url: string) => void;
  onBranchBlur: () => void;
}

function DetectedLine({ inspection, dockerfilePath, port, buildpacks, strategy }: {
  inspection: Inspection; dockerfilePath: string; port: number; buildpacks: BuildpacksCapability; strategy: NewApplicationForm['build_strategy'];
}) {
  if (inspection.state === 'loading') return <p className="text-xs text-muted-foreground">Reading the repository…</p>;
  if (inspection.state === 'failed') return <p className="text-xs text-warning">{inspection.message}</p>;
  if (inspection.state !== 'done') return null;
  const { info } = inspection;
  if (info.dockerfiles.length === 0 && missingDockerfileFallsBack(buildpacks, strategy) && info.preflight) {
    const { preflight } = info;
    return (
      <Notice tone={preflight.deployable ? 'info' : 'warning'} title={preflight.deployable ? `No Dockerfile found: ${preflight.label}` : preflight.label}>
        {preflight.summary} {preflight.fix}
      </Notice>
    );
  }
  if (info.dockerfiles.length === 0 && missingDockerfileFallsBack(buildpacks, strategy)) {
    return (
      <Notice tone="info" title="No Dockerfile found: Launchpad will build with buildpacks">
        Buildpacks detect {languageList(buildpacks)} projects from files such as package.json, requirements.txt or go.mod at the build context root. Set the port below to the one your app listens on.
      </Notice>
    );
  }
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

export function RepositoryStep({ form, set, urlInvalid, portInvalid, showPort = true, showPicker = true, inspection, buildpacks, sourceProviders, sourceProvider, onSourceProviderChange, onPickRepo, onUrlChange, onBranchBlur }: Props) {
  const [pickerReason, setPickerReason] = useState<string | null>(null);
  const [pickerCode, setPickerCode] = useState<string | null>(null);
  const [manual, setManual] = useState(false);
  const showUrl = manual || pickerReason !== null;
  const dockerfiles = inspection.state === 'done' ? inspection.info.dockerfiles : [];
  const defaultBranch = inspection.state === 'done' ? inspection.info.default_branch : null;
  const strategies = strategyOptions(buildpacks);
  const active = sourceProviders.find((p) => p.id === sourceProvider) ?? sourceProviders[0];
  const reportUnavailable = (reason: string, code?: string) => {
    setPickerReason(reason);
    setPickerCode(code ?? null);
  };
  const changeProvider = (id: string) => {
    setPickerReason(null);
    setPickerCode(null);
    setManual(false);
    onSourceProviderChange(id);
  };

  return (
    <div className="space-y-5">
      {showPicker && <>
      {showUrl && sourceProviders.length > 1 && (
        <div role="radiogroup" aria-label="Where the code lives" className="flex flex-wrap gap-2">
          {sourceProviders.map((p) => {
            const checked = p.id === active.id;
            return (
              <button key={p.id} type="button" role="radio" aria-checked={checked} onClick={() => changeProvider(p.id)}
                className={cn(
                  'inline-flex items-center gap-2 rounded-md border border-border px-3 py-1.5 text-sm outline-none transition-colors hover:bg-surface-1 focus-visible:ring-2 focus-visible:ring-ring/60',
                  checked && 'border-brand bg-brand-soft text-foreground',
                )}>
                <SourceMark id={p.id} size={16} />
                {p.label}
              </button>
            );
          })}
        </div>
      )}
      {pickerReason === null && (
        <RepoPicker selected={form.project_remote_url || null} onSelect={onPickRepo} onUnavailable={reportUnavailable} />
      )}
      {pickerReason !== null && (
        <Notice tone="info" title="Your repositories could not be listed"
          action={active.oauth && pickerCode && RECONNECT_CODES.has(pickerCode) ? (
            <Button type="button" size="sm" onClick={() => void sourcesApi.startOAuth(active.oauth!.path)}>Connect {active.label}</Button>
          ) : undefined}>
          {pickerReason} You can also connect a source under Settings, or paste the repository URL.
        </Notice>
      )}

      {showUrl ? (
        <Field id="app-github-url" label={`${active.label} URL`} hint={repoUrlPlaceholder(active.id)}
          error={urlInvalid ? `Enter a ${active.label} repository URL.` : undefined} fix={urlInvalid ? `It looks like ${repoUrlPlaceholder(active.id)}.` : undefined}>
          <Input id="app-github-url" value={form.project_remote_url} onChange={(e) => onUrlChange(e.target.value)}
            placeholder={repoUrlPlaceholder(active.id)} className="font-mono"
            aria-invalid={urlInvalid || undefined} aria-describedby={urlInvalid ? fieldErrorId('app-github-url') : fieldHintId('app-github-url')} />
        </Field>
      ) : (
        <p className="text-xs text-muted-foreground">
          {form.project_remote_url ? (
            <>Selected <span className="font-mono text-foreground">{shortRepoName(form.project_remote_url)}</span>. </>
          ) : null}
          <button type="button" onClick={() => setManual(true)} className="rounded-sm font-medium text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
            Paste a URL instead
          </button>
        </p>
      )}
      </>}

      {form.project_remote_url && (
        <div className="space-y-4">
          {showPicker && <DetectedLine inspection={inspection} dockerfilePath={form.dockerfile_path} port={form.port} buildpacks={buildpacks} strategy={form.build_strategy} />}
          <div className="grid gap-4 sm:grid-cols-2">
            <Field id="app-branch" label="Branch" hint={defaultBranch ? `Default: ${defaultBranch}` : 'Deploys build this branch'}>
              <Input id="app-branch" value={form.project_branch} onChange={(e) => set('project_branch', e.target.value)} onBlur={onBranchBlur} className="font-mono"
                list={defaultBranch ? 'app-branch-options' : undefined} autoComplete="off" aria-describedby={fieldHintId('app-branch')} />
              {defaultBranch && <datalist id="app-branch-options"><option value={defaultBranch} /></datalist>}
            </Field>
            {showPort && <Field id="app-port" label="Port" hint="What the container listens on" error={portInvalid ? APP_PORT_ERROR : undefined}>
              <Input id="app-port" type="number" value={Number.isNaN(form.port) ? '' : form.port}
                onChange={(e) => set('port', e.target.value === '' ? NaN : parseInt(e.target.value, 10))}
                min={MIN_APP_PORT} max={MAX_APP_PORT} className="font-mono"
                aria-invalid={portInvalid || undefined} aria-describedby={portInvalid ? fieldErrorId('app-port') : fieldHintId('app-port')} />
            </Field>}
          </div>
          {strategies.length > 0 && (
            <Field id="app-build-strategy" label="Build with" hint={strategyHint(buildpacks, form.build_strategy)}>
              <Select value={form.build_strategy} onValueChange={(v) => v && set('build_strategy', v)}>
                <SelectTrigger id="app-build-strategy" className="w-full"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {strategies.map((o) => (
                    <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
          )}
          <div className="grid gap-4 sm:grid-cols-2">
            {usesDockerfilePath(buildpacks, form.build_strategy) && (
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
            )}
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
