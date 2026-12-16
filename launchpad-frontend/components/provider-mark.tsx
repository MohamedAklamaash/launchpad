import type { CloudProvider } from '@/types/infrastructure';
import { BrandMarkIcon } from '@/components/brand-mark';
import { adapterFor } from '@/lib/providers';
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

export function PreviewChip({ className }: { className?: string }) {
  return (
    <span
      className={cn('rounded-sm border border-warning/45 bg-background px-1.5 py-px font-mono text-[0.6875rem] leading-4 text-warning', className)}
      title="Preview: tested with stubbed cloud tools and simulated provisioning, not yet verified on a real account"
    >
      Preview
    </span>
  );
}

export function ProviderBadge({
  provider,
  preview,
  className,
}: {
  provider: CloudProvider;
  preview?: boolean;
  className?: string;
}) {
  return (
    <span className={cn('inline-flex items-center gap-1.5 text-xs text-muted-foreground', className)}>
      <ProviderMark provider={provider} size={16} />
      <span className="font-medium text-foreground/90">{adapterFor(provider).label}</span>
      {preview && <PreviewChip />}
    </span>
  );
}
