import { ProviderMark, StatusChip } from '@/components/provider-mark';
import { PROVIDER_ADAPTERS } from '@/lib/providers';
import { cn } from '@/lib/utils';

export function CloudsStrip({ className }: { className?: string }) {
  const beta = PROVIDER_ADAPTERS.filter((a) => a.status === 'beta').map((a) => a.label);
  return (
    <div className={cn('space-y-2', className)}>
      <ul aria-label="Supported clouds" className="flex flex-wrap items-center gap-x-5 gap-y-2">
        {PROVIDER_ADAPTERS.map((a) => (
          <li key={a.id} className="flex items-center gap-2 text-sm text-foreground">
            <ProviderMark provider={a.id} size={20} />
            {a.label}
            <StatusChip status={a.status} />
          </li>
        ))}
      </ul>
      {beta.length > 0 && (
        <p className="text-xs text-muted-foreground">
          {beta.join(' and ')} {beta.length === 1 ? 'is' : 'are'} in Beta: live and real-capable, not yet verified on a real account.
        </p>
      )}
    </div>
  );
}
