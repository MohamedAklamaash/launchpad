import type { CloudProvider } from '@/types/infrastructure';
import { BrandMarkIcon } from '@/components/brand-mark';
import { adapterFor } from '@/lib/providers';
import type { ProviderStatus } from '@/lib/providers/status';
import { cn } from '@/lib/utils';

/**
 * The provider's official mark, from the registry. Hidden from the accessibility tree by
 * default because the provider label is printed next to it almost everywhere; pass
 * `labelled` when it stands alone (a bare icon in a dense row) and it gets the label.
 */
export function ProviderMark({
  provider,
  size = 24,
  labelled = false,
  className,
}: {
  provider: CloudProvider;
  size?: number;
  labelled?: boolean;
  className?: string;
}) {
  const adapter = adapterFor(provider);
  return <BrandMarkIcon mark={adapter.mark} size={size} label={labelled ? adapter.label : undefined} className={className} />;
}

// Tooltips are STATUS_NOTES (lib/providers/status.ts), inlined to keep the /login bundle in budget.
const CHIP = {
  beta: ['Beta', 'border-info/45 text-info', 'Beta: live and real-capable, not yet verified on a real account.'],
  preview: ['Preview', 'border-warning/45 text-warning', 'Preview: simulated on demo deployments only; not usable for real yet.'],
} as const;

/** The status chip for a Beta or Preview provider or compute target; nothing for GA. */
export function StatusChip({ status, className }: { status: ProviderStatus | null | undefined; className?: string }) {
  if (status !== 'beta' && status !== 'preview') return null;
  const [label, tone, note] = CHIP[status];
  return (
    <span className={cn('rounded-sm border bg-background px-1.5 py-px font-mono text-[0.6875rem] leading-4', tone, className)} title={note}>
      {label}
    </span>
  );
}
