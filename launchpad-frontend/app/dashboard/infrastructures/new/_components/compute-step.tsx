import dynamic from 'next/dynamic';
import { Input } from '@/components/ui/input';
import { ChoiceCard, ChoiceGroup } from '@/components/ui/choice-card';
import { Field, fieldHintId } from '@/components/ui/field';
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
  maxCpu: number;
  maxMemory: number;
  estimate?: CostEstimate;
  set: (k: string, v: string | number) => void;
};

export function ComputeStep({ computeType, options, providerLabel, maxCpu, maxMemory, estimate, set }: ComputeStepProps) {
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

      <details className="group rounded-md border border-border bg-surface-1">
        <summary className="cursor-pointer select-none px-3 py-2 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60">
          Advanced: resource ceilings
        </summary>
        <div className="space-y-3 border-t border-border px-3 py-3">
          <p className="text-xs text-muted-foreground">
            The most CPU and memory all apps on this infrastructure may use together. The defaults fit a handful of small apps; you can raise them later in Settings.
          </p>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field id="infra-cpu" label="Max CPU" hint="vCPU">
              <Input id="infra-cpu" type="number" step="0.25" min={0.25} value={Number.isNaN(maxCpu) ? '' : maxCpu}
                onChange={(e) => set('max_cpu', e.target.value === '' ? NaN : parseFloat(e.target.value))}
                className="font-mono" aria-describedby={fieldHintId('infra-cpu')} />
            </Field>
            <Field id="infra-mem" label="Max memory" hint="GB">
              <Input id="infra-mem" type="number" step="0.5" min={0.5} value={Number.isNaN(maxMemory) ? '' : maxMemory}
                onChange={(e) => set('max_memory', e.target.value === '' ? NaN : parseFloat(e.target.value))}
                className="font-mono" aria-describedby={fieldHintId('infra-mem')} />
            </Field>
          </div>
        </div>
      </details>
    </div>
  );
}
