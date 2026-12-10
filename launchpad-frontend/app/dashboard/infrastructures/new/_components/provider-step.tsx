import { ProviderMark, PreviewChip } from '@/components/provider-mark';
import type { ProviderCapability } from '@/lib/cloud-providers';
import { cn } from '@/lib/utils';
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
    <div role="group" aria-label="Cloud provider" className="grid gap-2">
      {providers.map((p) => {
        const isSelected = selected === p.id;
        return (
          <button
            key={p.id}
            type="button"
            disabled={!p.available}
            aria-pressed={isSelected}
            onClick={() => onSelect(p.id)}
            className={cn(
              'flex items-center gap-3 rounded-md border px-3 py-3 text-left outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring/60',
              isSelected ? 'border-brand bg-brand-soft ring-1 ring-brand' : 'border-border hover:border-hairline-strong hover:bg-surface-1',
              !p.available && 'cursor-not-allowed opacity-50 hover:bg-transparent',
            )}
          >
            <ProviderMark provider={p.id} size={32} />
            <span className="min-w-0 flex-1">
              <span className="flex items-center gap-2">
                <span className="text-sm font-medium text-foreground">{p.label}</span>
                {p.status === 'preview' && <PreviewChip />}
              </span>
              <span className="mt-0.5 block text-xs text-muted-foreground">
                {p.available ? adapterFor(p.id).blurb : 'Not available on this deployment'}
              </span>
            </span>
          </button>
        );
      })}
    </div>
  );
}
