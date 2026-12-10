'use client';

import { MapPin } from 'lucide-react';
import { ProviderMark, PreviewChip } from '@/components/provider-mark';
import { PROVIDER_META, computeLabel, providerOf, providerStatusOf, regionOf } from '@/lib/cloud-providers';
import { usePlatformStore } from '@/lib/store/platform';
import { cn } from '@/lib/utils';
import type { Infrastructure } from '@/types/infrastructure';

type InfraLike = Pick<Infrastructure, 'cloud_provider' | 'compute_type' | 'provider_status' | 'region' | 'metadata'>;

export function useIsPreview(infra: InfraLike): boolean {
  const providers = usePlatformStore((s) => s.providers);
  return providerStatusOf(infra, providers) === 'preview';
}

export function InfraMeta({ infra, className, showRegion = true }: { infra: InfraLike; className?: string; showRegion?: boolean }) {
  const provider = providerOf(infra);
  const preview = useIsPreview(infra);
  const region = regionOf(infra);
  return (
    <span className={cn('inline-flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground', className)}>
      <span className="inline-flex items-center gap-1.5">
        <ProviderMark provider={provider} size={16} />
        <span className="font-medium text-foreground/90">{PROVIDER_META[provider].label}</span>
      </span>
      <span aria-hidden="true" className="text-hairline-strong">/</span>
      <span>{computeLabel(infra.compute_type)}</span>
      {showRegion && region && (
        <>
          <span aria-hidden="true" className="text-hairline-strong">/</span>
          <span className="inline-flex items-center gap-1 font-mono">
            <MapPin className="size-3" aria-hidden="true" />
            {region}
          </span>
        </>
      )}
      {preview && <PreviewChip />}
    </span>
  );
}
