import type { CloudProvider } from '@/types/infrastructure';
import { BrandMarkIcon } from '@/components/brand-mark';
import { adapterFor } from '@/lib/providers';
import { STATUS_NOTES, type ProviderStatus } from '@/lib/providers/status';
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

const CHIP_TONE: Record<Exclude<ProviderStatus, 'ga'>, string> = {
  beta: 'border-info/45 text-info',
  preview: 'border-warning/45 text-warning',
};

/** The status chip for a Beta or Preview provider or compute target; nothing for GA. */
export function StatusChip({ status, className }: { status: ProviderStatus | null | undefined; className?: string }) {
  if (status !== 'beta' && status !== 'preview') return null;
  return (
    <span
      className={cn('rounded-sm border bg-background px-1.5 py-px font-mono text-[0.6875rem] leading-4', CHIP_TONE[status], className)}
      title={STATUS_NOTES[status]}
    >
      {status === 'beta' ? 'Beta' : 'Preview'}
    </span>
  );
}

export function ProviderBadge({
  provider,
  status,
  className,
}: {
  provider: CloudProvider;
  status?: ProviderStatus;
  className?: string;
}) {
  return (
    <span className={cn('inline-flex items-center gap-1.5 text-xs text-muted-foreground', className)}>
      <ProviderMark provider={provider} size={16} />
      <span className="font-medium text-foreground/90">{adapterFor(provider).label}</span>
      <StatusChip status={status} />
    </span>
  );
}
