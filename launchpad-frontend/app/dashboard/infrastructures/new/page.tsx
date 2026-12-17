'use client';

import { useEffect, useMemo, useState } from 'react';
import dynamic from 'next/dynamic';
import { useRouter } from 'next/navigation';
import { Button } from '@/components/ui/button';
import { PageHeader } from '@/components/layout/page-header';
import { ArrowLeft, ArrowRight } from 'lucide-react';
import { infrastructureApi, AwsRegion } from '@/lib/api/infrastructures';
import { infrastructureOpsApi } from '@/lib/api/infrastructure-ops';
import { adapterFor, DEFAULT_PROVIDER, type ComputeDescriptor } from '@/lib/providers';
import { statusOf, type ProviderCapability } from '@/lib/cloud-providers';
import { useProviders } from '@/lib/use-providers';
import { parseCostEstimate } from '@/lib/cost';
import { ORGS_ENABLED } from '@/lib/orgs-enabled';
import { CloudProvider, ComputeType, InfrastructureCreate, InfrastructureCreateResponse } from '@/types/infrastructure';
import { toast } from 'sonner';
import { wizardSteps } from './_lib/constants';
import { useRegionDropdown } from './_lib/use-region-dropdown';
import { Stepper } from './_components/stepper';
import { ProviderStep } from './_components/provider-step';
import { AccountStep } from './_components/account-step';
import { ComputeStep } from './_components/compute-step';
import { TtlField } from './_components/ttl-field';
import { BeforeYouCreate, WizardSummary } from './_components/wizard-summary';

// Only needed once the infrastructure exists; keeps the onboarding command builders out of the wizard's first load.
const ConnectAccountView = dynamic(() => import('./_components/connect-account-view').then((m) => m.ConnectAccountView));

/** The compute to preselect: the deployment's default, else the registry's recommended one, else the first enabled. */
function defaultComputeFor(provider: CloudProvider, caps: ProviderCapability | undefined): ComputeType {
  const adapter = adapterFor(provider);
  const enabled = caps?.compute.filter((c) => c.enabled) ?? [];
  const fromCaps = enabled.find((c) => c.id === caps?.defaultCompute) ?? enabled.find((c) => adapter.compute[c.id]?.recommended) ?? enabled[0];
  if (fromCaps) return fromCaps.id;
  const entries = Object.entries(adapter.compute) as [ComputeType, ComputeDescriptor][];
  return (entries.find(([, d]) => d.recommended) ?? entries[0])[0];
}

function defaultRegionFor(provider: CloudProvider, caps: ProviderCapability | undefined): string {
  const regionList = caps?.regions ?? [];
  const preferred = adapterFor(provider).defaultRegion;
  return regionList.length === 0 || regionList.some((r) => r.value === preferred) ? preferred : regionList[0].value;
}

export default function NewInfrastructurePage() {
  const router = useRouter();
  const { providers } = useProviders();
  const [loading, setLoading] = useState(false);
  const [fallbackRegions, setFallbackRegions] = useState<AwsRegion[]>([]);
  const [createdInfra, setCreatedInfra] = useState<InfrastructureCreateResponse | null>(null);
  const [step, setStep] = useState(0);
  const [ttlHours, setTtlHours] = useState<number | null>(null);
  const [orgDefaultTtl, setOrgDefaultTtl] = useState<number | null>(null);

  const [formData, setFormData] = useState({
    cloud_provider: DEFAULT_PROVIDER as CloudProvider,
    name: '',
    code: '',
    compute_type: defaultComputeFor(DEFAULT_PROVIDER, undefined),
    region: adapterFor(DEFAULT_PROVIDER).defaultRegion,
    max_cpu: 4,
    max_memory: 8,
  });

  const provider = providers.find((p) => p.id === formData.cloud_provider) ?? providers[0];
  const legacyRegions = !!provider?.regionsFromLegacyEndpoint;

  useEffect(() => {
    if (legacyRegions) infrastructureApi.listRegions().then(setFallbackRegions).catch(() => { });
  }, [legacyRegions]);

  useEffect(() => {
    if (!ORGS_ENABLED) return;
    infrastructureOpsApi.getTtlDefault().then((d) => setOrgDefaultTtl(d.default_ttl_hours ?? null)).catch(() => { });
  }, []);

  // Capabilities arrive after first paint: once they do, make sure the preselected compute is one
  // this deployment offers (it is registry-driven, never a literal compute id here).
  useEffect(() => {
    if (!provider) return;
    const enabled = provider.compute.filter((c) => c.enabled).map((c) => c.id);
    if (enabled.length > 0 && !enabled.includes(formData.compute_type)) {
      const next = defaultComputeFor(provider.id, provider);
      setFormData((p) => ({ ...p, compute_type: next }));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only re-run when the capabilities for the chosen provider change
  }, [provider]);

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
    setFormData((p) => ({ ...p, cloud_provider: id, code: '', compute_type: defaultComputeFor(id, caps), region: defaultRegionFor(id, caps) }));
  };

  const enabledCompute = provider?.compute.filter((c) => c.enabled).map((c) => c.id) ?? [];
  const code = formData.code.trim();
  const checks = {
    provider: !!provider?.available,
    name: formData.name.trim().length > 0,
    code: meta.idPattern.test(code),
    region: !hasRegions || formData.region.length > 0,
    compute: enabledCompute.includes(formData.compute_type),
    cpu: formData.max_cpu > 0,
    memory: formData.max_memory > 0,
  };
  const stepValid = [checks.provider, checks.name && checks.code && checks.region, checks.compute && checks.cpu && checks.memory];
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
        ...(ttlHours !== null ? { ttl_hours: ttlHours } : {}),
        ...meta.createExtras(formData.region),
      };
      const infra = await infrastructureApi.create(payload);
      setCreatedInfra(infra);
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
                region={hasRegions ? { dropdown: regionDropdown, selected: formData.region, selectedLabel: selectedRegionLabel } : undefined}
                set={set}
              />
            )}

            {step === 2 && (
              <>
              <ComputeStep
                computeType={formData.compute_type}
                options={provider?.compute ?? []}
                providerLabel={meta.label}
                maxCpu={formData.max_cpu}
                maxMemory={formData.max_memory}
                estimate={parseCostEstimate(provider?.compute.find((c) => c.id === formData.compute_type)?.baselineCost)}
                set={set}
              />
              <TtlField value={ttlHours} orgDefaultHours={orgDefaultTtl} onChange={setTtlHours} />
              </>
            )}
          </div>

          {isLast && <BeforeYouCreate provider={formData.cloud_provider} computeType={formData.compute_type} className="lg:hidden" />}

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
          status={statusOf({ cloud_provider: formData.cloud_provider, provider_status: provider?.status, compute_type: formData.compute_type })}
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
