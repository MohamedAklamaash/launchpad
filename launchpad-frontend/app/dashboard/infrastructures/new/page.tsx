'use client';

import { useEffect, useMemo, useState } from 'react';
import { useRouter } from 'next/navigation';
import { Button } from '@/components/ui/button';
import { PageHeader } from '@/components/layout/page-header';
import { ArrowLeft, ArrowRight } from 'lucide-react';
import { infrastructureApi, AwsRegion } from '@/lib/api/infrastructures';
import { adapterFor, DEFAULT_PROVIDER } from '@/lib/providers';
import { useProviders } from '@/lib/use-providers';
import { CloudProvider, ComputeType, InfrastructureCreate, InfrastructureCreateResponse } from '@/types/infrastructure';
import { toast } from 'sonner';
import { wizardSteps } from './_lib/constants';
import { useRegionDropdown } from './_lib/use-region-dropdown';
import { Stepper } from './_components/stepper';
import { ProviderStep } from './_components/provider-step';
import { AccountStep } from './_components/account-step';
import { RegionStep } from './_components/region-step';
import { ComputeStep } from './_components/compute-step';
import { ConnectAccountView } from './_components/connect-account-view';
import { WizardSummary } from './_components/wizard-summary';

export default function NewInfrastructurePage() {
  const router = useRouter();
  const { providers } = useProviders();
  const [loading, setLoading] = useState(false);
  const [fallbackRegions, setFallbackRegions] = useState<AwsRegion[]>([]);
  const [createdInfra, setCreatedInfra] = useState<InfrastructureCreateResponse | null>(null);
  const [step, setStep] = useState(0);

  const [formData, setFormData] = useState({
    cloud_provider: DEFAULT_PROVIDER as CloudProvider,
    name: '',
    code: '',
    compute_type: 'ecs_fargate' as ComputeType,
    region: adapterFor(DEFAULT_PROVIDER).defaultRegion,
    max_cpu: 4,
    max_memory: 8,
  });

  const provider = providers.find((p) => p.id === formData.cloud_provider) ?? providers[0];
  const legacyRegions = !!provider?.regionsFromLegacyEndpoint;

  useEffect(() => {
    if (legacyRegions) infrastructureApi.listRegions().then(setFallbackRegions).catch(() => { });
  }, [legacyRegions]);
  const meta = adapterFor(formData.cloud_provider);
  const regions = useMemo(
    () => (legacyRegions ? fallbackRegions : provider?.regions ?? []),
    [legacyRegions, provider, fallbackRegions],
  );
  const regionDropdown = useRegionDropdown(regions);
  const hasRegions = legacyRegions || regions.length > 0;
  const steps = wizardSteps(formData.cloud_provider, hasRegions);

  const set = (k: string, v: string | number) => setFormData((p) => ({ ...p, [k]: v }));

  const selectProvider = (id: CloudProvider) => {
    if (id === formData.cloud_provider) return;
    const caps = providers.find((p) => p.id === id);
    const enabled = caps?.compute.filter((c) => c.enabled) ?? [];
    const firstCompute = (enabled.find((c) => c.id === caps?.defaultCompute) ?? enabled[0])?.id ?? formData.compute_type;
    const regionList = caps?.regions ?? [];
    const preferred = adapterFor(id).defaultRegion;
    const region = regionList.length === 0 || regionList.some((r) => r.value === preferred) ? preferred : regionList[0].value;
    setFormData((p) => ({ ...p, cloud_provider: id, code: '', compute_type: firstCompute, region }));
  };

  const enabledCompute = provider?.compute.filter((c) => c.enabled).map((c) => c.id) ?? [];
  const code = formData.code.trim();
  const checks = {
    provider: !!provider?.available,
    name: formData.name.trim().length > 0,
    code: meta.idPattern.test(code),
    compute: enabledCompute.includes(formData.compute_type),
    cpu: formData.max_cpu > 0,
    memory: formData.max_memory > 0,
    region: !hasRegions || formData.region.length > 0,
  };
  const stepValid = [checks.provider, checks.name && checks.code, checks.compute && checks.cpu && checks.memory, checks.region]
    .slice(0, steps.length);
  const firstInvalid = stepValid.findIndex((v) => !v);
  const gate = firstInvalid === -1 ? steps.length - 1 : firstInvalid;
  const allReady = Object.values(checks).every(Boolean);
  const isLast = step === steps.length - 1;

  useEffect(() => {
    if (step > gate) setStep(gate);
  }, [gate, step]);

  const go = (i: number) => setStep(i);
  const next = () => { if (!isLast && stepValid[step]) go(step + 1); };
  const back = () => { if (step > 0) go(step - 1); else router.back(); };

  const selectedRegionLabel = regions.find((r) => r.value === formData.region)?.label ?? formData.region;

  const create = async () => {
    setLoading(true);
    try {
      const payload: InfrastructureCreate = {
        name: formData.name,
        cloud_provider: formData.cloud_provider,
        code,
        compute_type: formData.compute_type,
        ...(hasRegions ? { region: formData.region } : {}),
        max_cpu: formData.max_cpu,
        max_memory: formData.max_memory,
        ...meta.createExtras(formData.region),
      };
      const infra = await infrastructureApi.create(payload);
      setCreatedInfra(infra);
      toast.success(`${meta.accountNoun[0].toUpperCase()}${meta.accountNoun.slice(1)} added. Run the script to finish onboarding.`);
    } catch (err: unknown) {
      const error = err as { response?: { data?: { error?: string } } };
      toast.error(error.response?.data?.error || 'Could not create the infrastructure');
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
    <div className="reveal mx-auto grid w-full max-w-lg gap-8 lg:max-w-5xl lg:grid-cols-[minmax(0,1fr)_19rem]">
      <div className="min-w-0 space-y-6">
        <button onClick={() => router.back()} className="flex items-center gap-1.5 rounded-md text-xs text-muted-foreground transition-colors hover:text-foreground">
          <ArrowLeft className="size-3.5" /> Back
        </button>

        <PageHeader
          title="New infrastructure"
          description="Connect a cloud account. Launchpad provisions the network, registry and compute inside it."
        />

        <Stepper titles={steps.map((s) => s.title)} current={step} gate={gate} onSelect={go} />

        <form onSubmit={onSubmit} className="space-y-6">
          <div key={step} className="reveal space-y-4 rounded-lg border border-border bg-card p-5">
            <div>
              <h2 className="text-sm font-medium text-foreground">{steps[step].title}</h2>
              <p className="mt-0.5 text-xs text-muted-foreground">{steps[step].blurb}</p>
            </div>

            {step === 0 && <ProviderStep providers={providers} selected={formData.cloud_provider} onSelect={selectProvider} />}

            {step === 1 && (
              <AccountStep
                provider={formData.cloud_provider}
                name={formData.name}
                code={formData.code}
                codeInvalid={code !== '' && !checks.code}
                set={set}
              />
            )}

            {step === 2 && (
              <ComputeStep
                computeType={formData.compute_type}
                options={provider?.compute ?? []}
                maxCpu={formData.max_cpu}
                maxMemory={formData.max_memory}
                set={set}
              />
            )}

            {step === 3 && (
              <RegionStep
                dropdown={regionDropdown}
                selectedRegion={formData.region}
                selectedRegionLabel={selectedRegionLabel}
                set={set}
              />
            )}
          </div>

          <div className="flex items-center gap-3">
            <Button type="button" variant="outline" size="lg" onClick={back}>
              <ArrowLeft className="size-3.5" /> {step === 0 ? 'Cancel' : 'Back'}
            </Button>
            <span className="text-xs text-muted-foreground">Step {step + 1} of {steps.length}</span>
            <div className="ml-auto">
              {isLast ? (
                <Button type="submit" size="lg" disabled={loading || !allReady}>
                  {loading ? 'Creating…' : 'Create infrastructure'}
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
      <div className="hidden lg:block lg:pt-24">
        <WizardSummary
          provider={formData.cloud_provider}
          preview={provider?.status === 'preview'}
          name={formData.name}
          code={formData.code}
          computeType={formData.compute_type}
          regionLabel={formData.region ? selectedRegionLabel : ''}
          hasRegion={hasRegions}
          maxCpu={formData.max_cpu}
          maxMemory={formData.max_memory}
        />
      </div>
    </div>
  );
}
