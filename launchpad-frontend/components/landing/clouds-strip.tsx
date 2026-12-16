import { PreviewChip, ProviderMark } from '@/components/provider-mark';
import { PROVIDER_ADAPTERS } from '@/lib/providers';
import { cn } from '@/lib/utils';

export function CloudsStrip({ className }: { className?: string }) {
  const preview = PROVIDER_ADAPTERS.filter((a) => a.previewByDefault).map((a) => a.label);
  return (
    <div className={cn('space-y-2', className)}>
      <ul aria-label="Supported clouds" className="flex flex-wrap items-center gap-x-5 gap-y-2">
        {PROVIDER_ADAPTERS.map((a) => (
          <li key={a.id} className="flex items-center gap-2 text-sm text-foreground">
            <ProviderMark provider={a.id} size={20} />
            {a.label}
            {a.previewByDefault && <PreviewChip />}
          </li>
        ))}
      </ul>
      {preview.length > 0 && (
        <p className="text-xs text-muted-foreground">
          {preview.join(' and ')} {preview.length === 1 ? 'is' : 'are'} in Preview: tested with stubbed cloud tools and simulated
          provisioning, not yet verified on a real account.
        </p>
      )}
    </div>
  );
}
