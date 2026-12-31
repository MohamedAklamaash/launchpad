import type { CloudProvider } from '@/types/infrastructure';
import { BrandMarkIcon } from '@/components/brand-mark';
import { adapterFor } from '@/lib/providers';
import type { ProviderStatus } from '@/lib/providers/status';
import { cn } from '@/lib/utils';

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

const CHIP = {
  beta: ['Beta', 'border-info/45 text-info', 'Beta: live and real-capable, not yet verified on a real account.'],
  preview: ['Preview', 'border-warning/45 text-warning', 'Preview: simulated on demo deployments only; not usable for real yet.'],
} as const;

export function StatusChip({ status, className }: { status: ProviderStatus | null | undefined; className?: string }) {
  if (status !== 'beta' && status !== 'preview') return null;
  const [label, tone, note] = CHIP[status];
  return (
    <span className={cn('rounded-sm border bg-background px-1.5 py-px font-mono text-[0.6875rem] leading-4', tone, className)} title={note}>
      {label}
    </span>
  );
}
