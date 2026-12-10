import { MapPin } from 'lucide-react';
import { ProviderMark, PreviewChip } from '@/components/provider-mark';
import { adapterFor, computeLabel, isPreview, providerOf, regionOf } from '@/lib/cloud-providers';
import { cn } from '@/lib/utils';
import type { Infrastructure } from '@/types/infrastructure';

type InfraLike = Pick<Infrastructure, 'cloud_provider' | 'compute_type' | 'provider_status' | 'region' | 'metadata'>;

function Sep() {
  return <span aria-hidden="true" className="text-muted-foreground/50">/</span>;
}

export function InfraMeta({ infra, className, showRegion = true }: { infra: InfraLike; className?: string; showRegion?: boolean }) {
  const provider = providerOf(infra);
  const region = regionOf(infra);
  return (
    <span className={cn('inline-flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground', className)}>
      <span className="inline-flex items-center gap-1.5">
        <ProviderMark provider={provider} size={16} />
        <span className="font-medium text-foreground/90">{adapterFor(provider).label}</span>
      </span>
      <Sep />
      <span>{computeLabel(infra.compute_type)}</span>
      {showRegion && region && (
        <>
          <Sep />
          <span className="inline-flex items-center gap-1 font-mono">
            <MapPin className="size-3" aria-hidden="true" />
            {region}
          </span>
        </>
      )}
      {isPreview(infra) && <PreviewChip />}
    </span>
  );
}
