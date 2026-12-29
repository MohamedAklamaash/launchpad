import dynamic from 'next/dynamic';
import { ChoiceCard, ChoiceGroup } from '@/components/ui/choice-card';
import { COMPUTE_KINDS, type ProviderCompute } from '@/lib/cloud-providers';
import { COMPUTE_REGISTRY } from '@/lib/providers';
import { StatusChip } from '@/components/provider-mark';
import type { CostEstimate } from '@/lib/cost';
import type { ComputeType } from '@/types/infrastructure';

const CostEstimateLine = dynamic(() => import('@/components/cost-estimate').then((m) => m.CostEstimateLine));

type ComputeStepProps = {
  computeType: ComputeType;
  options: ProviderCompute[];
  providerLabel: string;
  estimate?: CostEstimate;
  set: (k: string, v: string | number) => void;
};

export function ComputeStep({ computeType, options, providerLabel, estimate, set }: ComputeStepProps) {
  const ordered = [...options].sort((a, b) => COMPUTE_KINDS[a.kind].order - COMPUTE_KINDS[b.kind].order);
  const current = COMPUTE_REGISTRY[computeType];
  return (
    <div className="space-y-5">
      <div className="space-y-1.5">
        <div className="flex items-baseline justify-between">
          <span id="compute-label" className="text-xs font-medium text-foreground/90">Compute target</span>
          <span className="text-xs text-muted-foreground">Can’t be changed later</span>
        </div>
        <ChoiceGroup labelledBy="compute-label" columns={2}>
          {ordered.map((o) => {
            const d = COMPUTE_REGISTRY[o.id];
            const title = o.label.replace(` (${COMPUTE_KINDS[o.kind].label})`, '');
            return (
              <ChoiceCard
                key={o.id}
                selected={computeType === o.id}
                onSelect={() => set('compute_type', o.id)}
                title={title}
                eyebrow={COMPUTE_KINDS[o.kind].label}
                description={d?.blurb}
                recommended={d?.recommended}
                chip={o.status === 'preview' ? <StatusChip status="preview" /> : undefined}
                meta={d?.provisionMinutes ? `${d.provisionMinutes} min to set up` : undefined}
                disabled={!o.enabled}
                disabledReason="Not enabled on this deployment."
              />
            );
          })}
        </ChoiceGroup>
        {current?.costHint && (
          <p className="pt-1 text-xs text-muted-foreground">
            <span className="font-medium text-foreground">What {providerLabel} bills for this: </span>
            {current.costHint}.
          </p>
        )}
        {estimate && <CostEstimateLine estimate={estimate} className="pt-2" />}
      </div>

    </div>
  );
}
