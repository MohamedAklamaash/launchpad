import { Input } from '@/components/ui/input';
import { COMPUTE_KINDS, computeBlurb, type ProviderCompute } from '@/lib/cloud-providers';
import { PreviewChip } from '@/components/provider-mark';
import { cn } from '@/lib/utils';
import type { ComputeType } from '@/types/infrastructure';
import { Field } from './field';

type ComputeStepProps = {
  computeType: ComputeType;
  options: ProviderCompute[];
  maxCpu: number;
  maxMemory: number;
  set: (k: string, v: string | number) => void;
};

export function ComputeStep({ computeType, options, maxCpu, maxMemory, set }: ComputeStepProps) {
  const ordered = [...options].sort((a, b) => COMPUTE_KINDS[a.kind].order - COMPUTE_KINDS[b.kind].order);
  return (
    <div className="space-y-4">
      <div role="group" aria-labelledby="compute-label" className="space-y-1.5">
        <div className="flex items-baseline justify-between">
          <span id="compute-label" className="text-xs font-medium text-foreground/90">Compute target</span>
          <span className="text-xs text-muted-foreground">Can’t be changed later</span>
        </div>
        <div className="grid gap-2 sm:grid-cols-2">
          {ordered.map((o) => {
            const selected = computeType === o.id;
            return (
              <button
                key={o.id}
                type="button"
                disabled={!o.enabled}
                aria-pressed={selected}
                onClick={() => set('compute_type', o.id)}
                className={cn(
                  'rounded-md border px-3 py-2.5 text-left outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring/60',
                  selected ? 'border-brand bg-brand-soft' : 'border-border hover:bg-muted/50',
                  !o.enabled && 'cursor-not-allowed opacity-50 hover:bg-transparent',
                )}
              >
                <p className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
                  {COMPUTE_KINDS[o.kind].label}
                  {o.status === 'preview' && <PreviewChip />}
                </p>
                <p className={cn('text-sm font-medium', selected ? 'text-brand' : 'text-foreground')}>{o.label.replace(` (${COMPUTE_KINDS[o.kind].label})`, '')}</p>
                <p className="mt-0.5 text-xs text-muted-foreground">
                  {o.enabled ? computeBlurb(o.id) : 'Not enabled on this deployment'}
                </p>
              </button>
            );
          })}
        </div>
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field id="infra-cpu" label="Max CPU" hint="vCPU">
          <Input id="infra-cpu" type="number" step="0.25" min={0.25} value={Number.isNaN(maxCpu) ? '' : maxCpu}
            onChange={(e) => set('max_cpu', e.target.value === '' ? NaN : parseFloat(e.target.value))}
            className="font-mono" />
        </Field>
        <Field id="infra-mem" label="Max memory" hint="GB">
          <Input id="infra-mem" type="number" step="0.5" min={0.5} value={Number.isNaN(maxMemory) ? '' : maxMemory}
            onChange={(e) => set('max_memory', e.target.value === '' ? NaN : parseFloat(e.target.value))}
            className="font-mono" />
        </Field>
      </div>
    </div>
  );
}
