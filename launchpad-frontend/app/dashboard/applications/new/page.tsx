'use client';

import { Suspense, useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import dynamic from 'next/dynamic';
import { ArrowLeft, ChevronRight } from 'lucide-react';
import { PageHeader } from '@/components/layout/page-header';
import { isValidAppPort } from '@/lib/app-port';
import { COMMAND_KEYS, commandsValid, createCommandPayload, methodFor, visibleFields, type CommandContext, type CommandField, type CommandValues } from '@/lib/build-commands';
import { buildPlan, connectInfraHref, isValidAppName } from '@/lib/deploy-plan';
import { DEFAULT_JOB_FIELDS, jobFieldsValid, kindAvailable, kindOptions as buildKindOptions, type JobFormFields } from '@/lib/jobs';
import { isRepoUrl } from '@/lib/source-providers';
import { useBuildpacks } from '@/lib/use-buildpacks';
import { useProviders } from '@/lib/use-providers';
import { usePlatformStore } from '@/lib/store/platform';
import { useSourceProviders } from '@/lib/use-source-providers';
import { cn } from '@/lib/utils';
import { useCronPreview } from './_lib/use-cron-preview';
import { useNewApp } from './_lib/use-new-app';
import { PlanCard } from './_components/plan-card';
import { RunsOn } from './_components/runs-on';
import { SourcePicker } from './_components/source-picker';

// Opened on demand: the build fields, size, variables, database and previews.
const AdvancedSettings = dynamic(() => import('./_components/advanced-settings'));

function NewApplicationPageInner() {
  const router = useRouter();
  const buildpacks = useBuildpacks();
  const sourceProviders = useSourceProviders();
  const { providers } = useProviders();
  const backgroundJobs = usePlatformStore((s) => s.backgroundJobs);
  const previewsAvailable = usePlatformStore((s) => s.previewDeployments);
  const [job, setJob] = useState<JobFormFields>(DEFAULT_JOB_FIELDS);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [advancedSeen, setAdvancedSeen] = useState(false);
  const app = useNewApp(sourceProviders);
  const { form, inspection, selectedInfra } = app;
  const cardRef = useRef<HTMLElement | null>(null);

  const appKinds = providers
    .find((p) => p.id === selectedInfra?.cloud_provider)
    ?.compute.find((c) => c.id === selectedInfra?.compute_type)?.appKinds ?? ['web'];
  const kindOptions = buildKindOptions(backgroundJobs, appKinds);
  const activeJob: JobFormFields = backgroundJobs && kindAvailable(job.kind, appKinds) ? job : { ...job, kind: 'web' };
  const preview = useCronPreview(activeJob.kind === 'cron', activeJob.schedule, activeJob.timezone);
  const isWeb = activeJob.kind === 'web';

  const hasRepo = isRepoUrl(app.sourceProvider, form.project_remote_url);
  const reading = inspection.state === 'loading';
  const plan = inspection.state === 'done' ? buildPlan(inspection.info, buildpacks, form.build_strategy, form.dockerfile_path, form.start_command) : null;
  const detected = inspection.state === 'done' ? inspection.info.preflight : null;
  const commandContext: CommandContext = {
    method: methodFor(inspection.state === 'done' ? inspection.info.dockerfiles.length > 0 : null, buildpacks.enabled, form.build_strategy),
    commands: detected?.commands,
    overridable: detected?.overridable,
  };
  const commandValues: CommandValues = { install: form.install_command, build: form.build_command, start: form.start_command };
  const commandFields = visibleFields(commandContext).filter((f) => isWeb || f !== 'start');
  const nameInvalid = form.name !== '' && !isValidAppName(form.name);

  const blocker = (() => {
    if (reading) return 'Reading the repository…';
    if (app.all === null) return 'Checking your accounts…';
    if (!selectedInfra) return 'Connect a cloud account to deploy.';
    if (!isValidAppName(form.name)) return 'Give the app a name: lowercase letters, numbers and hyphens.';
    if (isWeb && !isValidAppPort(form.port)) return 'Set a port from 1 to 65535 under Advanced settings.';
    if (!commandsValid(commandValues)) return 'Fix the commands under Advanced settings.';
    if (!jobFieldsValid(activeJob, preview.state === 'valid')) return 'Finish the job settings under Advanced settings.';
    if (plan && !plan.deployable) return 'This repository cannot be built as it is. The plan above says what to change.';
    return null;
  })();

  useEffect(() => {
    if (hasRepo) cardRef.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }, [hasRepo, form.project_remote_url]);

  const toggleAdvanced = () => {
    setAdvancedSeen(true);
    setAdvancedOpen((o) => !o);
  };

  const onSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (blocker === null && !app.loading) void app.launch(activeJob, createCommandPayload(commandValues, commandFields));
  };

  const urlInvalid = form.project_remote_url.trim() !== '' && !hasRepo;
  const repoProps = {
    buildpacks, form, set: app.set, urlInvalid, portInvalid: isWeb && !isValidAppPort(form.port), showPort: isWeb, inspection,
    sourceProviders, sourceProvider: app.sourceProvider, onSourceProviderChange: app.changeSourceProvider, onPickRepo: app.pickRepo,
    onUrlChange: app.urlChange, onBranchBlur: app.branchBlur,
  };

  return (
    <div className="reveal mx-auto w-full max-w-2xl space-y-6">
      <button onClick={() => router.back()} className="flex items-center gap-1.5 rounded-md text-xs text-muted-foreground transition-colors hover:text-foreground">
        <ArrowLeft className="size-3.5" /> Back
      </button>

      <PageHeader title="Deploy an application" description="Pick a repository. Launchpad works out how to build and run it, then deploys it to your own cloud account." />

      <form onSubmit={onSubmit} className="space-y-4">
        <div className="space-y-3 rounded-lg border border-border bg-card p-5">
          <div>
            <h2 className="text-sm font-medium text-foreground">Repository</h2>
            <p className="mt-0.5 text-xs text-muted-foreground">The most recently used come first. Search to find the rest.</p>
          </div>
          <SourcePicker
            url={form.project_remote_url}
            urlInvalid={urlInvalid}
            sourceProviders={sourceProviders}
            sourceProvider={app.sourceProvider}
            onSourceProviderChange={app.changeSourceProvider}
            onPickRepo={app.pickRepo}
            onUrlChange={app.urlChange}
          />
        </div>

        {hasRepo && (
          <>
            <PlanCard
              cardRef={cardRef}
              form={form}
              sourceProvider={app.sourceProvider}
              inspection={inspection}
              plan={plan}
              kind={activeJob.kind}
              infra={selectedInfra}
              machineSize={app.machineSizes.find((m) => m.id === app.machineSize)}
              nameInvalid={nameInvalid}
              onName={(name) => app.set('name', name)}
              autoDeploy={app.extras.autoDeploy}
              onAutoDeploy={(autoDeploy) => app.setExtras((x) => ({ ...x, autoDeploy }))}
              runsOn={
                <RunsOn eligible={app.eligible} selected={selectedInfra} all={app.all} waiting={app.waiting}
                  connectHref={connectInfraHref(form.project_remote_url, form.project_branch)}
                  onSelect={(id) => app.set('infrastructure_id', id)} />
              }
              missingEnv={app.envRows.filter(([k, v]) => v === '' && app.needed.includes(k)).map(([k]) => k)}
              onOpenEnv={() => { setAdvancedSeen(true); setAdvancedOpen(true); }}
              blocker={blocker}
              loading={app.loading}
            />

            <div className="rounded-lg border border-border bg-card">
              <button type="button" aria-expanded={advancedOpen} aria-controls="advanced-settings" onClick={toggleAdvanced}
                className="flex w-full items-center gap-2 rounded-lg px-4 py-3 text-left outline-none transition-colors hover:bg-surface-1 focus-visible:ring-2 focus-visible:ring-ring/60">
                <ChevronRight className={cn('size-4 text-muted-foreground transition-transform motion-reduce:transition-none', advancedOpen && 'rotate-90')} aria-hidden="true" />
                <span className="text-sm font-medium text-foreground">Advanced settings</span>
                <span className="truncate text-xs text-muted-foreground">Branch, port, build, size, variables, database, previews</span>
              </button>
              <div id="advanced-settings" role="region" aria-label="Advanced settings" hidden={!advancedOpen} className="border-t border-border p-5">
                {advancedSeen && (
                  <AdvancedSettings
                    repo={repoProps}
                    commands={{
                      context: commandContext, values: commandValues, includeStart: isWeb,
                      onChange: (field: CommandField, value: string) => app.set(COMMAND_KEYS[field], value),
                    }}
                    settings={{
                      form, set: app.set, infra: selectedInfra, machineSizes: app.machineSizes, machineSize: app.machineSize,
                      envRows: app.envRows, needed: app.needed, onEnvRowsChange: app.setEnvRows,
                      kindOptions, job: activeJob, onJobChange: (patch) => setJob((p) => ({ ...p, ...patch })), preview,
                      extras: app.extras, onExtras: (patch) => app.setExtras((x) => ({ ...x, ...patch })), previewsAvailable,
                    }}
                  />
                )}
              </div>
            </div>
          </>
        )}
      </form>
    </div>
  );
}

export default function NewApplicationPage() {
  return (
    <Suspense>
      <NewApplicationPageInner />
    </Suspense>
  );
}
