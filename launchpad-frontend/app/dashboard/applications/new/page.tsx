'use client';

import { Suspense, useState, useEffect, useCallback, useRef } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import Link from 'next/link';
import dynamic from 'next/dynamic';
import { Button } from '@/components/ui/button';
import { buttonVariants } from '@/components/ui/button-variants';
import { EmptyState } from '@/components/ui/empty-state';
import { PageHeader } from '@/components/layout/page-header';
import { ArrowLeft, ArrowRight, Server } from 'lucide-react';
import { applicationApi } from '@/lib/api/applications';
import { infrastructureApi } from '@/lib/api/infrastructures';
import type { GithubRepository } from '@/lib/api/github';
import { sourcesApi } from '@/lib/api/sources';
import { DEFAULT_SOURCE_PROVIDER, isRepoUrl } from '@/lib/source-providers';
import { useSourceProviders } from '@/lib/use-source-providers';
import { Infrastructure } from '@/types/infrastructure';
import { computeMachineSizes, computeSizing } from '@/lib/cloud-providers';
import { missingDockerfileFallsBack, type BuildStrategy } from '@/lib/build-strategy';
import { DEFAULT_APP_PORT, isValidAppPort, portAfterInspection } from '@/lib/app-port';
import { useBuildpacks } from '@/lib/use-buildpacks';
import { toast } from 'sonner';
import { useProviders } from '@/lib/use-providers';
import { usePlatformStore } from '@/lib/store/platform';
import { DEFAULT_JOB_FIELDS, jobFieldsValid, jobPayload, kindAvailable, kindOptions as buildKindOptions, type JobFormFields } from '@/lib/jobs';
import { useCronPreview } from './_lib/use-cron-preview';
import { RepositoryStep, type Inspection } from './_components/repository-step';
import { Stepper } from './_components/stepper';
import { WizardSummary } from './_components/wizard-summary';
import { STEPS } from './_lib/constants';
import { readableCreateError } from './_lib/create-error';

// The second step; loaded when the wizard reaches it.
const SettingsStep = dynamic(() => import('./_components/settings-step').then((m) => m.SettingsStep));

function NewApplicationPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const infraId = searchParams.get('infra');

  const [loading, setLoading] = useState(false);
  const [infrastructures, setInfrastructures] = useState<Infrastructure[]>([]);
  const [infraTotal, setInfraTotal] = useState<number | null>(null);
  const [envVars, setEnvVars] = useState<Array<{ key: string; value: string }>>([]);
  const [step, setStep] = useState(0);
  const buildpacks = useBuildpacks();
  const [inspection, setInspection] = useState<Inspection>({ state: 'idle' });
  const [nameTouched, setNameTouched] = useState(false);
  const portTouched = useRef(false);
  const [job, setJob] = useState<JobFormFields>(DEFAULT_JOB_FIELDS);
  const { providers } = useProviders();
  const sourceProviders = useSourceProviders();
  const [sourceProvider, setSourceProvider] = useState(DEFAULT_SOURCE_PROVIDER);
  const backgroundJobs = usePlatformStore((s) => s.backgroundJobs);
  const [form, setForm] = useState({
    infrastructure_id: infraId || '',
    name: '',
    description: '',
    project_remote_url: '',
    project_branch: 'main',
    dockerfile_path: 'Dockerfile',
    build_strategy: 'auto' as BuildStrategy,
    build_context: '',
    port: DEFAULT_APP_PORT,
    machine_size: '',
  });

  const set = (k: string, v: string | number) => {
    if (k === 'name') setNameTouched(true);
    if (k === 'port') portTouched.current = true;
    setForm((p) => ({ ...p, [k]: v }));
  };

  const selectedInfra = infrastructures.find((i) => i.id === form.infrastructure_id);
  const machineSizes = selectedInfra && computeSizing(selectedInfra.compute_type) === 'machine'
    ? computeMachineSizes(selectedInfra.compute_type)
    : [];
  const machineSize = machineSizes.find((m) => m.id === form.machine_size)?.id ?? machineSizes[0]?.id ?? '';

  const appKinds = providers
    .find((p) => p.id === selectedInfra?.cloud_provider)
    ?.compute.find((c) => c.id === selectedInfra?.compute_type)?.appKinds ?? ['web'];
  const kindOptions = buildKindOptions(backgroundJobs, appKinds);
  const activeJob: JobFormFields = backgroundJobs && kindAvailable(job.kind, appKinds) ? job : { ...job, kind: 'web' };
  const preview = useCronPreview(activeJob.kind === 'cron', activeJob.schedule, activeJob.timezone);
  const isWeb = activeJob.kind === 'web';

  const checks = {
    infra: form.infrastructure_id.trim().length > 0,
    name: /^[a-z0-9]([-a-z0-9]*[a-z0-9])?$/.test(form.name),
    url: isRepoUrl(sourceProvider, form.project_remote_url),
    port: !isWeb || (isValidAppPort(form.port)),
    job: jobFieldsValid(activeJob, preview.state === 'valid'),
  };
  const sourceBuildable = !(
    inspection.state === 'done' && inspection.info.dockerfiles.length === 0
    && missingDockerfileFallsBack(buildpacks, form.build_strategy) && inspection.info.preflight?.deployable === false
  );
  const stepValid = [checks.url && checks.port && sourceBuildable, checks.infra && checks.name && checks.job];
  const firstInvalid = stepValid.findIndex((v) => !v);
  const gate = firstInvalid === -1 ? STEPS.length - 1 : firstInvalid;

  const infraName = selectedInfra?.name;
  // A step the user cannot be on yet (an earlier one became invalid) falls back to the gate.
  const current = Math.min(step, gate);
  const isLast = current === STEPS.length - 1;

  useEffect(() => {
    infrastructureApi.list()
      .then((data) => {
        const eligible = data.filter((i) => i.status === 'ACTIVE' && !i.exited_at);
        setInfrastructures(eligible);
        setInfraTotal(data.length);
        if (infraId && !eligible.some((i) => i.id === infraId)) {
          setForm((p) => ({ ...p, infrastructure_id: '' }));
        } else if (!infraId && eligible.length === 1) {
          setForm((p) => ({ ...p, infrastructure_id: eligible[0].id }));
        }
      })
      .catch(() => toast.error('Could not load your infrastructure', { id: 'app-new-infra-load' }));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- run once on mount only; infraId is read from the initial URL and does not need to re-trigger this fetch.
  }, []);

  // Reads the repository once a URL is known: default branch, Dockerfile, port and a name.
  const inspect = useCallback((url: string, branch?: string, provider: string = sourceProvider) => {
    if (!isRepoUrl(provider, url)) return;
    setInspection({ state: 'loading' });
    sourcesApi
      .repositoryInfo(provider, url.trim(), branch)
      .then((info) => {
        setInspection({ state: 'done', info });
        setForm((p) => ({
          ...p,
          project_branch: branch || info.default_branch || p.project_branch,
          dockerfile_path: info.dockerfile_path ?? p.dockerfile_path,
          port: portAfterInspection(info.port, portTouched.current, p.port),
          name: !nameTouched && !p.name && info.suggested_name ? info.suggested_name : p.name,
        }));
      })
      .catch((err: unknown) => {
        const error = err as { response?: { data?: { error?: string } } };
        setInspection({ state: 'failed', message: error.response?.data?.error || 'Could not read the repository; check the branch, Dockerfile and port by hand.' });
      });
  }, [nameTouched, sourceProvider]);

  const pickRepo = (repo: GithubRepository) => {
    const provider = repo.source ?? sourceProvider;
    setSourceProvider(provider);
    portTouched.current = false;
    setForm((p) => ({ ...p, project_remote_url: repo.html_url, project_branch: repo.default_branch, port: DEFAULT_APP_PORT }));
    inspect(repo.html_url, repo.default_branch, provider);
  };

  const urlChange = (url: string) => {
    portTouched.current = false;
    setForm((p) => ({ ...p, project_remote_url: url, port: DEFAULT_APP_PORT }));
    setInspection({ state: 'idle' });
    if (isRepoUrl(sourceProvider, url)) inspect(url);
  };

  const changeSourceProvider = (id: string) => {
    setSourceProvider(id);
    portTouched.current = false;
    setForm((p) => ({ ...p, project_remote_url: '', port: DEFAULT_APP_PORT }));
    setInspection({ state: 'idle' });
  };

  const branchBlur = () => {
    if (inspection.state === 'done' && inspection.info.branch !== form.project_branch) inspect(form.project_remote_url, form.project_branch);
  };

  const selectInfra = (id: string) => set('infrastructure_id', id);

  const go = (i: number) => setStep(i);
  const next = () => { if (!isLast && stepValid[current]) go(current + 1); };
  const back = () => { if (current > 0) go(current - 1); else router.back(); };

  const launch = async () => {
    setLoading(true);
    try {
      const envs = envVars.reduce((acc, { key, value }) => { if (key) acc[key] = value; return acc; }, {} as Record<string, string>);
      const app = await applicationApi.create({
        ...form,
        ...(sourceProvider === DEFAULT_SOURCE_PROVIDER ? {} : { source_provider: sourceProvider }),
        ...(isWeb ? {} : { port: undefined }),
        machine_size: machineSize || undefined,
        envs,
        ...jobPayload(activeJob),
      });
      router.push(`/dashboard/applications/${app.id}`);
    } catch (err: unknown) {
      const error = err as { response?: { data?: { error?: string } } };
      toast.error(readableCreateError(error.response?.data?.error || 'Could not deploy the application.'));
    } finally {
      setLoading(false);
    }
  };

  const onSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (isLast) launch();
    else next();
  };

  const noInfra = infraTotal !== null && infrastructures.length === 0;

  return (
    <div className="reveal mx-auto grid w-full max-w-xl gap-8 lg:max-w-5xl lg:grid-cols-[minmax(0,1fr)_19rem]">
      <div className="min-w-0 space-y-6">
        <button onClick={() => router.back()} className="flex items-center gap-1.5 rounded-md text-xs text-muted-foreground transition-colors hover:text-foreground">
          <ArrowLeft className="size-3.5" /> Back
        </button>

        <PageHeader title="Deploy an application" description={`From a ${sourceProviders.length > 1 ? "Git" : "GitHub"} repository with a Dockerfile, built and run in your own cloud account.`} />

        {noInfra ? (
          <EmptyState
            icon={Server}
            title={infraTotal === 0 ? 'Connect a cloud account first' : 'No infrastructure is ready yet'}
            description={
              infraTotal === 0
                ? 'Applications deploy into one of your cloud accounts. Connect one, then come back to deploy.'
                : 'Applications can deploy once an infrastructure finishes setup. Check its progress on the Infrastructure page.'
            }
            action={
              infraTotal === 0 ? (
                <Link href="/dashboard/infrastructures/new" className={buttonVariants()}>New infrastructure</Link>
              ) : (
                <Link href="/dashboard/infrastructures" className={buttonVariants({ variant: 'outline' })}>View infrastructure</Link>
              )
            }
          />
        ) : (
          <>
            <Stepper current={current} gate={gate} onSelect={go} />

            <form onSubmit={onSubmit} className="space-y-6">
              <div key={current} className="reveal space-y-4 rounded-lg border border-border bg-card p-5">
                <div>
                  <h2 className="text-sm font-medium text-foreground">{STEPS[current].title}</h2>
                  <p className="mt-0.5 text-xs text-muted-foreground">{STEPS[current].blurb}</p>
                </div>

                {current === 0 && (
                  <RepositoryStep
                    buildpacks={buildpacks}
                    form={form}
                    set={set}
                    urlInvalid={form.project_remote_url.trim() !== '' && !checks.url}
                    portInvalid={!checks.port}
                    showPort={isWeb}
                    inspection={inspection}
                    sourceProviders={sourceProviders} sourceProvider={sourceProvider} onSourceProviderChange={changeSourceProvider} onPickRepo={pickRepo}
                    onUrlChange={urlChange}
                    onBranchBlur={branchBlur}
                  />
                )}

                {current === 1 && (
                  <SettingsStep
                    form={form}
                    set={set}
                    infrastructures={infrastructures}
                    infraName={infraName}
                    onSelectInfra={selectInfra}
                    nameInvalid={form.name !== '' && !checks.name}
                    machineSizes={machineSizes}
                    machineSize={machineSize}
                    envVars={envVars}
                    onEnvVarsChange={setEnvVars}
                    kindOptions={kindOptions}
                    job={activeJob}
                    onJobChange={(patch) => setJob((p) => ({ ...p, ...patch }))}
                    preview={preview}
                  />
                )}
              </div>

              <div className="flex items-center gap-3">
                <Button type="button" variant="outline" size="lg" onClick={back}>
                  <ArrowLeft className="size-3.5" /> {current === 0 ? 'Cancel' : 'Back'}
                </Button>
                <span className="text-xs text-muted-foreground">Step {current + 1} of {STEPS.length}</span>
                <div className="ml-auto">
                  {isLast ? (
                    <Button type="submit" size="lg" disabled={loading || stepValid.some((v) => !v)}>
                      {loading ? 'Deploying…' : 'Deploy application'}
                    </Button>
                  ) : (
                    <Button type="submit" size="lg" disabled={!stepValid[current]}>
                      Next <ArrowRight className="size-4" />
                    </Button>
                  )}
                </div>
              </div>
            </form>
          </>
        )}
      </div>
      {!noInfra && (
        <div className="hidden lg:block lg:pt-24">
          <WizardSummary form={form} kind={activeJob.kind} machineSize={machineSizes.find((m) => m.id === machineSize)} infra={selectedInfra} envCount={envVars.filter(({ key }) => key).length} />
        </div>
      )}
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
