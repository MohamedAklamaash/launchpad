import { ProviderMark, StatusChip } from '@/components/provider-mark';
import type { ProviderStatus } from '@/lib/providers/status';
import { adapterFor, COMPUTE_REGISTRY } from '@/lib/providers';
import { COMPUTE_KINDS } from '@/lib/cloud-providers';
import type { CloudProvider, ComputeType } from '@/types/infrastructure';

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[5.5rem_minmax(0,1fr)] items-baseline gap-3 py-2">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="min-w-0 text-sm text-foreground">{children}</dd>
    </div>
  );
}

function Unset() {
  return <span className="text-faint">Not set</span>;
}

/** The two things worth reading before pressing Create: what it costs, and what happens next. */
export function BeforeYouCreate({ provider, computeType, className }: { provider: CloudProvider; computeType: ComputeType; className?: string }) {
  const adapter = adapterFor(provider);
  const compute = COMPUTE_REGISTRY[computeType];
  return (
    <div className={className}>
      <div className="dot-grid rounded-lg border border-dashed border-border px-4 py-3.5 text-xs leading-relaxed text-muted-foreground">
        <p className="font-medium text-foreground">What happens next</p>
        {adapter.nextSteps ? (
          adapter.nextSteps.map((line, i) => <p key={line} className={i === 0 ? 'mt-1' : 'mt-2'}>{line}</p>)
        ) : (
          <>
            <p className="mt-1">
              You run one command in your {adapter.accountNoun}. It grants Launchpad a scoped role, and provisioning starts on its own
              {compute?.provisionMinutes ? `, usually ${compute.provisionMinutes} minutes` : ''}. Nothing is created until you run it.
            </p>
            <p className="mt-2">
              {compute?.costHint
                ? `Billed by ${adapter.label}: ${compute.costHint}.`
                : `Everything is created in your ${adapter.accountNoun} and billed by ${adapter.label}.`}
              {compute && (compute.costs === 'actual' ? ' Costs are read back from your bill.' : ' Costs shown in Launchpad are estimates.')}
            </p>
          </>
        )}
      </div>
    </div>
  );
}

export function WizardSummary({
  provider,
  status,
  name,
  code,
  computeType,
  regionLabel,
  hasRegion,
  maxCpu,
  maxMemory,
}: {
  provider: CloudProvider;
  status: ProviderStatus;
  name: string;
  code: string;
  computeType: ComputeType;
  regionLabel: string;
  hasRegion: boolean;
  maxCpu: number;
  maxMemory: number;
}) {
  const adapter = adapterFor(provider);
  const compute = COMPUTE_REGISTRY[computeType];
  return (
    <aside aria-label="Summary" className="sticky top-6 space-y-4">
      <div className="rounded-lg border border-border bg-card shadow-card">
        <h2 className="border-b border-border px-4 py-2.5 text-sm font-medium text-foreground">Summary</h2>
        <dl className="divide-y divide-border px-4">
          <Row label="Cloud">
            <span className="flex items-center gap-2">
              <ProviderMark provider={provider} size={16} />
              {adapter.label}
              <StatusChip status={status} />
            </span>
          </Row>
          <Row label="Name">{name.trim() ? <span className="block truncate">{name}</span> : <Unset />}</Row>
          <Row label={adapter.idLabel}>{code.trim() ? <span className="data block truncate">{code}</span> : <Unset />}</Row>
          {hasRegion && (
            <Row label="Region">{regionLabel ? <span className="data block truncate">{regionLabel}</span> : <Unset />}</Row>
          )}
          <Row label="Compute">
            {compute ? (
              <>
                {compute.label}
                <span className="block text-xs text-muted-foreground">{COMPUTE_KINDS[compute.kind].noun}</span>
              </>
            ) : (
              <Unset />
            )}
          </Row>
          <Row label="Ceilings">
            <span className="data">
              {maxCpu > 0 ? maxCpu : '–'} vCPU · {maxMemory > 0 ? maxMemory : '–'} GB
            </span>
          </Row>
          {compute?.costHint && (
            <Row label="Cost">
              <span className="text-xs">{compute.costHint}</span>
            </Row>
          )}
        </dl>
      </div>
      <BeforeYouCreate provider={provider} computeType={computeType} />
    </aside>
  );
}
