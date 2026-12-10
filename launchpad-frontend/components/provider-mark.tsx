import type { CloudProvider } from '@/types/infrastructure';
import { PROVIDER_META } from '@/lib/cloud-providers';
import { cn } from '@/lib/utils';

const MARK: Record<CloudProvider, { fill: string; ink: string; text: string; size: number }> = {
  aws: { fill: '#232f3e', ink: '#ffffff', text: 'aws', size: 9.5 },
  gcp: { fill: '#1a73e8', ink: '#ffffff', text: 'GCP', size: 8.5 },
  azure: { fill: '#0067b8', ink: '#ffffff', text: 'Az', size: 10 },
};

export function ProviderMark({ provider, size = 24, className }: { provider: CloudProvider; size?: number; className?: string }) {
  const m = MARK[provider];
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" className={cn('shrink-0', className)}>
      <rect width="24" height="24" rx="5" fill={m.fill} />
      <text
        x="12"
        y="12.5"
        textAnchor="middle"
        dominantBaseline="middle"
        fontFamily="ui-sans-serif, system-ui, sans-serif"
        fontSize={m.size}
        fontWeight={700}
        fill={m.ink}
      >
        {m.text}
      </text>
    </svg>
  );
}

export function PreviewChip({ className }: { className?: string }) {
  return (
    <span
      className={cn('rounded-sm border border-warning/45 px-1.5 py-px font-mono text-[0.6875rem] leading-4 text-warning', className)}
      title="Preview: verified against simulated cloud APIs, not yet on a real account"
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
      <span className="font-medium text-foreground/90">{PROVIDER_META[provider].label}</span>
      {preview && <PreviewChip />}
    </span>
  );
}

export function isPreviewProvider(provider: CloudProvider, status?: 'ga' | 'preview'): boolean {
  return status ? status === 'preview' : provider !== 'aws';
}
