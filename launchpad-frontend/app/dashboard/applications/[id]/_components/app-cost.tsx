import { CostEstimateLine } from '@/components/cost-estimate';
import type { AppCost } from '@/lib/cost';
import { Panel } from './panel';

/** What this one application costs per month in the customer's own cloud account: an estimate, never a bill. */
export function AppCostPanel({ cost, simulated }: { cost: AppCost | undefined; simulated: boolean }) {
  if (!cost) return null;
  return (
    <Panel title="Estimated cost">
      <CostEstimateLine estimate={cost} monthly />
      {cost.state === 'sleeping' && <p className="mt-1 text-xs text-muted-foreground">It is asleep now, so it costs less until you wake it.</p>}
      {simulated && <p className="mt-1 text-xs text-muted-foreground">Simulated: nothing is billed.</p>}
    </Panel>
  );
}
