import type { CloudProvider } from '@/types/infrastructure';
import { adapterFor } from '@/lib/providers';
import { cn } from '@/lib/utils';

export function ProviderMark({ provider, size = 24, className }: { provider: CloudProvider; size?: number; className?: string }) {
  const { mark: m, shortLabel } = adapterFor(provider);
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" className={cn('shrink-0', className)}>
      <rect width="24" height="24" rx="5" fill={m.fill} />
      <rect x="0.5" y="0.5" width="23" height="23" rx="4.5" fill="none" stroke="var(--hairline-strong)" />
      <text
        x="12"
        y="12.5"
        textAnchor="middle"
        dominantBaseline="middle"
        fontFamily="ui-sans-serif, system-ui, sans-serif"
        fontSize={shortLabel.length > 2 ? 8.5 : 10}
        fontWeight={700}
        fill={m.ink}
      >
        {shortLabel}
      </text>
    </svg>
  );
}

export function PreviewChip({ className }: { className?: string }) {
  return (
    <span
      className={cn('rounded-sm border border-warning/45 bg-background px-1.5 py-px font-mono text-[0.6875rem] leading-4 text-warning', className)}
      title="Preview: tested with stubbed cloud tools and simulated provisioning, not yet on a real account"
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
