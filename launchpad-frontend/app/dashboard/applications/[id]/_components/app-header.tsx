'use client';

import { Pin } from 'lucide-react';
import { StatusBadge } from '@/components/ui/status-badge';
import { HealthBadge } from '@/components/health-badge';
import { PageHeader } from '@/components/layout/page-header';
import { InfraMeta } from '@/components/infra-meta';
import Link from 'next/link';
import { kindBadge } from '@/lib/jobs';
import { Application } from '@/types/application';
import type { Infrastructure } from '@/types/infrastructure';

interface Props {
  app: Application;
  displayStatus: string;
  infra?: Infrastructure | null;
  children?: React.ReactNode;
}

export function AppHeader({ app, displayStatus, infra, children }: Props) {
  return (
    <PageHeader
      className="mb-0 sm:items-start"
      title={app.name}
      description={app.description}
      meta={
        <>
          <StatusBadge status={displayStatus} />
          {kindBadge(app.kind) && (
            <span className="inline-flex items-center rounded-sm border border-border bg-surface-1 px-1.5 py-0.5 text-2xs font-medium text-foreground">
              {kindBadge(app.kind)}
            </span>
          )}
          <HealthBadge app={app} simulated={infra?.is_mock} />
          {app.auto_deploy_paused && (
            <span className="inline-flex items-center gap-1 rounded-sm border border-warning/30 bg-warning-soft px-1.5 py-0.5 text-2xs text-foreground">
              <Pin className="size-3 text-warning" />
              Pinned
            </span>
          )}
          {infra && (
            <>
              <span aria-hidden="true" className="text-border">|</span>
              <span className="text-xs text-muted-foreground">Runs on</span>
              <InfraMeta infra={infra} />
              <span aria-hidden="true" className="text-muted-foreground/50">/</span>
              <Link href={`/dashboard/infrastructures/${infra.id}`} className="inline-flex min-h-6 items-center rounded-sm text-xs font-medium text-foreground/90 hover:underline">{infra.name}</Link>
            </>
          )}
        </>
      }
      actions={children}
    />
  );
}
