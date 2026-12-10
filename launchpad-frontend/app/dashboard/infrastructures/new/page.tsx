'use client';

import { useState, useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { Button } from '@/components/ui/button';
import { PageHeader } from '@/components/layout/page-header';
import { ArrowLeft, ArrowRight } from 'lucide-react';
import { infrastructureApi, AwsRegion } from '@/lib/api/infrastructures';
import { ComputeType, InfrastructureCreateResponse } from '@/types/infrastructure';
import { toast } from 'sonner';
import { STEPS } from './_lib/constants';
import { useRegionDropdown } from './_lib/use-region-dropdown';
import { Stepper } from './_components/stepper';
import { AccountStep } from './_components/account-step';
import { RegionStep } from './_components/region-step';
import { ComputeStep } from './_components/compute-step';
import { ConnectAccountView } from './_components/connect-account-view';

export default function NewInfrastructurePage() {
  const router = useRouter();
  const [loading, setLoading] = useState(false);
  const [regions, setRegions] = useState<AwsRegion[]>([]);
  const [enabledComputeTypes, setEnabledComputeTypes] = useState<ComputeType[]>(['ecs_fargate']);
  const regionDropdown = useRegionDropdown(regions);
  const [createdInfra, setCreatedInfra] = useState<InfrastructureCreateResponse | null>(null);
  const [step, setStep] = useState(0);

  const [formData, setFormData] = useState({
    name: '',
    cloud_provider: 'aws' as const,
    max_cpu: 4,
    max_memory: 8,
    code: '',
    compute_type: 'ecs_fargate' as ComputeType,
    aws_region: 'us-east-1',
  });

  useEffect(() => {
    infrastructureApi.listRegions().then(setRegions).catch(() => { });
    infrastructureApi
      .listCapabilities()
      .then((caps) =>
        setEnabledComputeTypes(caps.compute_types.filter((c) => c.enabled).map((c) => c.value)),
      )
      .catch(() => { });
  }, []);

  const set = (k: string, v: string | number) => setFormData((p) => ({ ...p, [k]: v }));

  const checks = {
    name: formData.name.trim().length > 0,
    code: /^\d{12}$/.test(formData.code.trim()),
    compute: enabledComputeTypes.includes(formData.compute_type),
    cpu: formData.max_cpu > 0,
    memory: formData.max_memory > 0,
  };
  const stepValid = [checks.name && checks.code, true, checks.compute && checks.cpu && checks.memory];
  const firstInvalid = stepValid.findIndex((v) => !v);
  const gate = firstInvalid === -1 ? STEPS.length - 1 : firstInvalid;
  const allReady = Object.values(checks).every(Boolean);
  const isLast = step === STEPS.length - 1;

  useEffect(() => {
    if (step > gate) setStep(gate);
  }, [gate, step]);

  const go = (i: number) => setStep(i);
  const next = () => { if (!isLast && stepValid[step]) go(step + 1); };
  const back = () => { if (step > 0) go(step - 1); else router.back(); };

  const selectedRegionLabel = regions.find((r) => r.value === formData.aws_region)?.label ?? formData.aws_region;

  const create = async () => {
    setLoading(true);
    try {
      const { aws_region, ...rest } = formData;
      const infra = await infrastructureApi.create({ ...rest, metadata: { aws_region } });
      setCreatedInfra(infra);
      toast.success('AWS account added. Run the script to finish onboarding.');
    } catch (err: unknown) {
      const error = err as { response?: { data?: { error?: string } } };
      toast.error(error.response?.data?.error || 'Failed to create infrastructure');
    } finally {
      setLoading(false);
    }
  };

  const onSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (isLast) create();
    else next();
  };

  if (createdInfra) return <ConnectAccountView createdInfra={createdInfra} />;

  return (
    <div className="reveal mx-auto w-full max-w-lg space-y-6">
      <button onClick={() => router.back()} className="flex items-center gap-1.5 rounded-md text-xs text-muted-foreground transition-colors hover:text-foreground">
        <ArrowLeft className="size-3.5" /> Back
      </button>

      <PageHeader
        title="Add an AWS account"
        description="Launchpad provisions a VPC, load balancer, registry and cluster inside it."
      />

      <Stepper current={step} gate={gate} onSelect={go} />

      <form onSubmit={onSubmit} className="space-y-6">
        <div key={step} className="reveal space-y-4 rounded-lg border border-border bg-card p-5">
          <div>
            <h2 className="text-sm font-medium text-foreground">{STEPS[step].title}</h2>
            <p className="mt-0.5 text-xs text-muted-foreground">{STEPS[step].blurb}</p>
          </div>

          {step === 0 && <AccountStep name={formData.name} code={formData.code} codeInvalid={formData.code.trim() !== '' && !checks.code} set={set} />}

          {step === 1 && (
            <RegionStep
              dropdown={regionDropdown}
              selectedRegion={formData.aws_region}
              selectedRegionLabel={selectedRegionLabel}
              set={set}
            />
          )}

          {step === 2 && (
            <ComputeStep
              computeType={formData.compute_type}
              maxCpu={formData.max_cpu}
              maxMemory={formData.max_memory}
              enabledComputeTypes={enabledComputeTypes}
              set={set}
            />
          )}
        </div>

        <div className="flex items-center gap-3">
          <Button type="button" variant="outline" size="lg" onClick={back}>
            <ArrowLeft className="size-3.5" /> {step === 0 ? 'Cancel' : 'Back'}
          </Button>
          <span className="text-xs text-muted-foreground">Step {step + 1} of {STEPS.length}</span>
          <div className="ml-auto">
            {isLast ? (
              <Button type="submit" size="lg" disabled={loading || !allReady}>
                {loading ? 'Creating…' : 'Create account'}
              </Button>
            ) : (
              <Button type="submit" size="lg" disabled={!stepValid[step]}>
                Next <ArrowRight className="size-4" />
              </Button>
            )}
          </div>
        </div>
      </form>
    </div>
  );
}
