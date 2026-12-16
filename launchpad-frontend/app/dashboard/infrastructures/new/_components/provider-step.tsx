import { ProviderMark, PreviewChip } from '@/components/provider-mark';
import { ChoiceCard, ChoiceGroup } from '@/components/ui/choice-card';
import type { ProviderCapability } from '@/lib/cloud-providers';
import { adapterFor } from '@/lib/providers';
import type { CloudProvider } from '@/types/infrastructure';

const PREVIEW_NOTE = 'Preview: simulated on this deployment, not yet run on a real account.';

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
        const preview = p.status === 'preview';
        return (
          <ChoiceCard
            key={p.id}
            selected={selected === p.id}
            onSelect={() => onSelect(p.id)}
            title={p.label}
            description={preview ? `${adapter.blurb} ${PREVIEW_NOTE}` : adapter.blurb}
            recommended={adapter.recommended}
            chip={preview ? <PreviewChip /> : undefined}
            mark={<ProviderMark provider={p.id} size={32} />}
            disabled={!p.available}
            disabledReason="Not available on this deployment."
          />
        );
      })}
    </ChoiceGroup>
  );
}
