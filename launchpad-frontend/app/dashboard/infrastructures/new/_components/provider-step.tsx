import { ProviderMark, StatusChip } from '@/components/provider-mark';
import { ChoiceCard, ChoiceGroup } from '@/components/ui/choice-card';
import { STATUS_NOTES } from '@/lib/providers/status';
import type { ProviderCapability } from '@/lib/cloud-providers';
import { adapterFor } from '@/lib/providers';
import type { CloudProvider } from '@/types/infrastructure';

export function ProviderStep({
  providers,
  selected,
  onSelect,
}: {
  providers: ProviderCapability[];
  selected: CloudProvider;
  onSelect: (p: CloudProvider) => void;
}) {
  return (
    <ChoiceGroup label="Cloud provider">
      {providers.map((p) => {
        const adapter = adapterFor(p.id);
        const note = p.status === 'ga' ? '' : ` ${STATUS_NOTES[p.status]}`;
        return (
          <ChoiceCard
            key={p.id}
            selected={selected === p.id}
            onSelect={() => onSelect(p.id)}
            title={p.label}
            description={`${adapter.blurb}${note}`}
            recommended={adapter.recommended}
            chip={p.status === 'ga' ? undefined : <StatusChip status={p.status} />}
            mark={<ProviderMark provider={p.id} size={32} />}
            disabled={!p.available}
            disabledReason="Not available on this deployment."
          />
        );
      })}
    </ChoiceGroup>
  );
}
