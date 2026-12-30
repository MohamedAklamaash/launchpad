'use client';

import { useState } from 'react';
import { Rocket } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Field, fieldErrorId, fieldHintId } from '@/components/ui/field';
import { Notice } from '@/components/ui/notice';
import { FixPullRequestAction } from '@/components/fix-pull-request/fix-pull-request-action';
import { SourceMark } from '@/components/source-mark';
import { shortRepoName } from '@/lib/source-providers';
import { computeSizing } from '@/lib/cloud-providers';
import type { BuildPlan } from '@/lib/deploy-plan';
import type { AppKind } from '@/types/application';
import type { Infrastructure } from '@/types/infrastructure';
import type { MachineSizeSpec } from '@/lib/providers/types';
import type { Inspection } from './repository-step';
import type { NewApplicationForm } from '../_lib/types';
import { SwitchRow } from './switch-row';

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-1 py-2.5 sm:grid-cols-[6rem_minmax(0,1fr)] sm:gap-3">
      <dt className="text-xs text-muted-foreground sm:pt-0.5">{label}</dt>
      <dd className="min-w-0 text-sm text-foreground">{children}</dd>
    </div>
  );
}

const SMALLEST = 'Smallest size: 0.25 vCPU, 0.5 GB. Change it under Advanced settings.';

interface Props {
  form: NewApplicationForm;
  sourceProvider: string;
  inspection: Inspection;
  plan: BuildPlan | null;
  kind: AppKind;
  infra?: Infrastructure;
  machineSize?: MachineSizeSpec;
  nameInvalid: boolean;
  onName: (name: string) => void;
  autoDeploy: boolean;
  onAutoDeploy: (on: boolean) => void;
  runsOn: React.ReactNode;
  /** Names from the repository's .env.example that no row holds a value for yet. */
  missingEnv: string[];
  onOpenEnv: () => void;
  blocker: string | null;
  loading: boolean;
  /** The repository changed: tells the card to put itself in view. */
  cardRef: React.RefObject<HTMLElement | null>;
}

function PortLine({ port, inspection }: { port: number; inspection: Inspection }) {
  const detected = inspection.state === 'done' && inspection.info.port;
  const served = inspection.state === 'done' && inspection.info.preflight?.port;
  return (
    <>
      <span className="data">{Number.isNaN(port) ? '–' : port}</span>
      <span className="block text-xs text-muted-foreground">
        {detected
          ? 'Read from the Dockerfile.'
          : served
            ? 'nginx will listen on it; any port works. Change it under Advanced settings.'
            : 'The default; your app must listen on it. Change it under Advanced settings.'}
      </span>
    </>
  );
}

function PlanFixAction({ form, sourceProvider, inspection }: Pick<Props, 'form' | 'sourceProvider' | 'inspection'>) {
  if (inspection.state !== 'done') return null;
  const { info } = inspection;
  const refused = info.preflight?.deployable === false;
  const noDockerfile = info.dockerfiles.length === 0;
  if (!refused && !noDockerfile) return null;
  return (
    <FixPullRequestAction
      source={{ kind: 'repository', provider: sourceProvider, url: form.project_remote_url, branch: form.project_branch, buildContext: form.build_context }}
      refused={refused}
      code={noDockerfile ? 'dockerfile_missing' : undefined}
    />
  );
}

export function PlanCard({ form, sourceProvider, inspection, plan, kind, infra, machineSize, nameInvalid, onName, autoDeploy, onAutoDeploy, runsOn, missingEnv, onOpenEnv, blocker, loading, cardRef }: Props) {
  const [lowercased, setLowercased] = useState(false);
  const reading = inspection.state === 'loading';
  const managed = infra ? computeSizing(infra.compute_type) === 'managed' : true;
  return (
    <section ref={cardRef} aria-labelledby="plan-title" className="scroll-mt-4 rounded-lg border border-border bg-card shadow-card">
      <div className="flex items-center justify-between gap-3 border-b border-border px-4 py-2.5">
        <h2 id="plan-title" className="text-sm font-medium text-foreground">Detected plan</h2>
        <span className="inline-flex min-w-0 items-center gap-1.5 font-mono text-xs text-muted-foreground">
          <SourceMark id={sourceProvider} size={14} />
          <span className="truncate">{shortRepoName(form.project_remote_url)}</span>
        </span>
      </div>

      <dl className="divide-y divide-border px-4" aria-busy={reading}>
        <Row label="Build">
          {reading || !plan ? (
            <span className="text-muted-foreground">Reading the repository…</span>
          ) : (
            <>
              <span className="font-medium">{plan.label}</span>
              <span className="block text-xs text-muted-foreground">{plan.detail}</span>
            </>
          )}
        </Row>
        {form.build_context && <Row label="Folder"><span className="data">{form.build_context}/</span><span className="block text-xs text-muted-foreground">Launchpad builds from this folder. Change it under Advanced settings.</span></Row>}
        <Row label="Branch"><span className="data">{form.project_branch || 'main'}</span></Row>
        {kind === 'web' ? (
          <Row label="Port"><PortLine port={form.port} inspection={inspection} /></Row>
        ) : (
          <Row label="Kind">{kind === 'cron' ? 'Cron job' : 'Background worker'}</Row>
        )}
        <Row label="Runs on">{runsOn}</Row>
        {infra && (
          <Row label="Size">
            {machineSize ? <><span className="data">{machineSize.id}</span><span className="block text-xs text-muted-foreground">{machineSize.vcpu} vCPU · {machineSize.memoryGb} GB</span></> : <span className="text-sm">{managed ? SMALLEST : 'Chosen by the target.'}</span>}
          </Row>
        )}
        {missingEnv.length > 0 && (
          <Row label="Variables">
            <span className="block text-xs text-muted-foreground">
              <span className="font-mono text-foreground">{missingEnv.slice(0, 3).join(', ')}</span>
              {missingEnv.length > 3 ? ` and ${missingEnv.length - 3} more` : ''} {missingEnv.length === 1 ? 'is' : 'are'} named in .env.example and not set.{' '}
              <button type="button" onClick={onOpenEnv} className="rounded-sm font-medium text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">Set variables</button>
            </span>
          </Row>
        )}
      </dl>

      {inspection.state === 'failed' && (
        <div className="px-4 pb-3"><Notice tone="warning" title="Could not read the repository">{inspection.message}</Notice></div>
      )}
      {plan && plan.tone === 'warning' && !reading && (
        <div className="px-4 pb-3">
          <Notice tone="warning" title={plan.label} action={<PlanFixAction form={form} sourceProvider={sourceProvider} inspection={inspection} />}>
            {plan.detail}
          </Notice>
        </div>
      )}
      {plan && plan.warnings.length > 0 && !reading && (
        <div className="space-y-2 px-4 pb-3">
          {plan.warnings.map((w) => <Notice key={w} tone="warning" title="Check before you deploy">{w}</Notice>)}
        </div>
      )}

      <div className="space-y-4 border-t border-border px-4 py-4">
        <Field id="app-app-name" label="App name" hint={lowercased ? 'Lowercased for you' : 'Lowercase letters, numbers and hyphens'}
          error={nameInvalid ? 'Use lowercase letters, numbers and hyphens.' : undefined} fix={nameInvalid ? 'Start and end with a letter or number.' : undefined}>
          <Input id="app-app-name" value={form.name} onChange={(e) => { const raw = e.target.value; setLowercased(raw !== raw.toLowerCase()); onName(raw.toLowerCase()); }}
            placeholder="my-app" required className="font-mono"
            aria-invalid={nameInvalid || undefined} aria-describedby={nameInvalid ? fieldErrorId('app-app-name') : fieldHintId('app-app-name')} />
        </Field>

        <SwitchRow id="auto-deploy" label={`Redeploy on every push to ${form.project_branch || 'main'}`} checked={autoDeploy} onChange={onAutoDeploy}
          note="Launchpad adds the push webhook where the provider allows it; otherwise it shows the webhook URL and secret once, to paste. Turn it off to deploy by hand." />

        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <p role="status" className="text-xs text-muted-foreground">{blocker}</p>
          <Button type="submit" size="lg" disabled={loading || blocker !== null} className="sm:min-w-32">
            <Rocket className="size-4" aria-hidden="true" />
            {loading ? 'Deploying…' : 'Deploy'}
          </Button>
        </div>
      </div>
    </section>
  );
}
