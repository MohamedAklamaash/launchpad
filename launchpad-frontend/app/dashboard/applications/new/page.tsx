'use client';

import { Suspense, useState, useEffect } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import Link from 'next/link';
import { Button } from '@/components/ui/button';
import { buttonVariants } from '@/components/ui/button-variants';
import { EmptyState } from '@/components/ui/empty-state';
import { PageHeader } from '@/components/layout/page-header';
import { ArrowLeft, ArrowRight, Server } from 'lucide-react';
import { applicationApi } from '@/lib/api/applications';
import { infrastructureApi } from '@/lib/api/infrastructures';
import { Infrastructure } from '@/types/infrastructure';
import { computeSizing } from '@/lib/cloud-providers';
import { toast } from 'sonner';
import { EnvironmentStep } from './_components/environment-step';
import { GeneralStep } from './_components/general-step';
import { RepositoryStep } from './_components/repository-step';
import { ResourcesStep } from './_components/resources-step';
import { Stepper } from './_components/stepper';
import { WizardSummary } from './_components/wizard-summary';
import {
  CPU_MEMORY_MAP,
  EKS_CPU_MAX,
  EKS_CPU_MIN,
  EKS_MEMORY_MAX,
  EKS_MEMORY_MIN,
  GITHUB_REPO_URL,
  STEPS,
} from './_lib/constants';
import { readableCreateError } from './_lib/create-error';

function NewApplicationPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const infraId = searchParams.get('infra');

  const [loading, setLoading] = useState(false);
  const [infrastructures, setInfrastructures] = useState<Infrastructure[]>([]);
  const [infraTotal, setInfraTotal] = useState<number | null>(null);
  const [envVars, setEnvVars] = useState<Array<{ key: string; value: string }>>([]);
  const [step, setStep] = useState(0);
  const [form, setForm] = useState({
    infrastructure_id: infraId || '',
    name: '',
    description: '',
    project_remote_url: '',
    project_branch: 'main',
    dockerfile_path: 'Dockerfile',
    build_context: '',
    port: 8080,
    alloted_cpu: 0.25,
    alloted_memory: 0.5,
  });

  const set = (k: string, v: string | number) => setForm((p) => ({ ...p, [k]: v }));

  const selectedInfra = infrastructures.find((i) => i.id === form.infrastructure_id);
  const rangeSizing = !!selectedInfra && computeSizing(selectedInfra.compute_type) === 'range';

  const checks = {
    infra: form.infrastructure_id.trim().length > 0,
    name: /^[a-z0-9]([-a-z0-9]*[a-z0-9])?$/.test(form.name),
    url: GITHUB_REPO_URL.test(form.project_remote_url.trim()),
    port: form.port >= 1024 && form.port <= 65535,
    cpu: rangeSizing
      ? form.alloted_cpu >= EKS_CPU_MIN && form.alloted_cpu <= EKS_CPU_MAX
      : form.alloted_cpu in CPU_MEMORY_MAP,
    memory: rangeSizing
      ? form.alloted_memory >= EKS_MEMORY_MIN && form.alloted_memory <= EKS_MEMORY_MAX
      : (CPU_MEMORY_MAP[form.alloted_cpu] ?? []).includes(form.alloted_memory),
  };
  const stepValid = [checks.infra && checks.name, checks.url, checks.port && checks.cpu && checks.memory, true];
  const firstInvalid = stepValid.findIndex((v) => !v);
  const gate = firstInvalid === -1 ? STEPS.length - 1 : firstInvalid;

  const infraName = selectedInfra?.name;
  const isLast = step === STEPS.length - 1;

  useEffect(() => {
    if (step > gate) setStep(gate);
  }, [gate, step]);

  useEffect(() => {
    infrastructureApi.list()
      .then((data) => {
        const eligible = data.filter((i) => i.status === 'ACTIVE' && !i.exited_at);
        setInfrastructures(eligible);
        setInfraTotal(data.length);
        if (infraId && !eligible.some((i) => i.id === infraId)) {
          set('infrastructure_id', '');
        }
      })
      .catch(() => toast.error('Could not load your infrastructure', { id: 'app-new-infra-load' }));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- run once on mount only, matching every other effect in this file; infraId is read from the initial URL and does not need to re-trigger this fetch.
  }, []);

  const selectInfra = (id: string) => {
    set('infrastructure_id', id);
    const infra = infrastructures.find((i) => i.id === id);
    if (infra && computeSizing(infra.compute_type) === 'range') return;
    const ladder = CPU_MEMORY_MAP[form.alloted_cpu];
    if (!ladder) {
      set('alloted_cpu', 0.25);
      set('alloted_memory', 0.5);
    } else if (!ladder.includes(form.alloted_memory)) {
      set('alloted_memory', ladder[0]);
    }
  };

  const go = (i: number) => setStep(i);
  const next = () => { if (!isLast && stepValid[step]) go(step + 1); };
  const back = () => { if (step > 0) go(step - 1); else router.back(); };

  const launch = async () => {
    setLoading(true);
    try {
      const envs = envVars.reduce((acc, { key, value }) => { if (key) acc[key] = value; return acc; }, {} as Record<string, string>);
      const app = await applicationApi.create({ ...form, envs });
      toast.success(`${app.name} is deploying.`);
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

  return (
    <div className="reveal mx-auto grid w-full max-w-xl gap-8 lg:max-w-5xl lg:grid-cols-[minmax(0,1fr)_19rem]">
      <div className="min-w-0 space-y-6">
        <button onClick={() => router.back()} className="flex items-center gap-1.5 rounded-md text-xs text-muted-foreground transition-colors hover:text-foreground">
          <ArrowLeft className="size-3.5" /> Back
        </button>

        <PageHeader title="Deploy an application" description="Build and deploy from a GitHub repository." />

        {infraTotal !== null && infrastructures.length === 0 ? (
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
            <Stepper current={step} gate={gate} onSelect={go} />

            <form onSubmit={onSubmit} className="space-y-6">
                <div key={step} className="reveal space-y-4 rounded-lg border border-border bg-card p-5">
                  <div>
                    <h2 className="text-sm font-medium text-foreground">{STEPS[step].title}</h2>
                    <p className="mt-0.5 text-xs text-muted-foreground">{STEPS[step].blurb}</p>
                  </div>

                  {step === 0 && (
                    <GeneralStep form={form} set={set} infrastructures={infrastructures} infraName={infraName} onSelectInfra={selectInfra} nameInvalid={form.name !== '' && !checks.name} />
                  )}

                  {step === 1 && <RepositoryStep form={form} set={set} urlInvalid={form.project_remote_url.trim() !== '' && !checks.url} />}

                  {step === 2 && <ResourcesStep form={form} set={set} rangeSizing={rangeSizing} portInvalid={!checks.port} />}

                  {step === 3 && (
                    <EnvironmentStep form={form} infraName={infraName} envVars={envVars} onEnvVarsChange={setEnvVars} />
                  )}
                </div>

              <div className="flex items-center gap-3">
                <Button type="button" variant="outline" size="lg" onClick={back}>
                  <ArrowLeft className="size-3.5" /> {step === 0 ? 'Cancel' : 'Back'}
                </Button>
                <span className="text-xs text-muted-foreground">Step {step + 1} of {STEPS.length}</span>
                <div className="ml-auto">
                  {isLast ? (
                    <Button type="submit" size="lg" disabled={loading}>
                      {loading ? 'Deploying…' : 'Deploy application'}
                    </Button>
                  ) : (
                    <Button type="submit" size="lg" disabled={!stepValid[step]}>
                      Next <ArrowRight className="size-4" />
                    </Button>
                  )}
                </div>
              </div>
            </form>
          </>
        )}
      </div>
      {!(infraTotal !== null && infrastructures.length === 0) && (
        <div className="hidden lg:block lg:pt-24">
          <WizardSummary form={form} infra={selectedInfra} envCount={envVars.filter(({ key }) => key).length} />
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
