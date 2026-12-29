'use client';

import { useRouter } from 'next/navigation';
import Link from 'next/link';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { StatusBadge } from '@/components/ui/status-badge';
import { HealthBadge } from '@/components/health-badge';
import { StatusRail } from '@/components/ui/data-table';
import { Plus, AppWindow } from 'lucide-react';
import { Infrastructure } from '@/types/infrastructure';
import { ApplicationSummary } from '@/types/application';

type ApplicationsSectionProps = {
  infra: Infrastructure;
  infraId: string;
  apps: ApplicationSummary[];
  canDeploy: boolean;
};

export function ApplicationsSection({ infra, infraId: id, apps, canDeploy }: ApplicationsSectionProps) {
  const router = useRouter();
  return (
    <section className="space-y-3" aria-labelledby="apps-title">
      <div className="flex items-center justify-between">
        <h2 id="apps-title" className="text-base font-semibold text-foreground">
          Applications <span className="font-normal text-muted-foreground">{apps.length}</span>
        </h2>
        {infra.status === 'ACTIVE' && canDeploy && apps.length > 0 && (
          <Button size="sm" onClick={() => router.push(`/dashboard/applications/new?infra=${id}`)}>
            <Plus className="size-3.5" /> Deploy
          </Button>
        )}
      </div>
      {apps.length === 0 ? (
        <EmptyState
          className={infra.status === 'ACTIVE' ? undefined : 'py-8'}
          icon={AppWindow}
          title="No applications yet"
          description={
            infra.status === 'ACTIVE'
              ? canDeploy
                ? 'Pick a GitHub repository with a Dockerfile. Launchpad builds the image in your account, pushes it to your registry and runs it here behind an HTTPS URL. A first build usually takes 3 to 6 minutes.'
                : 'Applications deployed here will show up in this list.'
              : 'Deploying opens once provisioning has finished and this infrastructure is Active.'
          }
          action={
            canDeploy ? (
              <Button
                size="sm"
                disabled={infra.status !== 'ACTIVE'}
                title={infra.status === 'ACTIVE' ? undefined : 'Available once this infrastructure is Active'}
                onClick={() => router.push(`/dashboard/applications/new?infra=${id}`)}
              >
                <Plus className="size-3.5" /> Deploy an application
              </Button>
            ) : undefined
          }
        />
      ) : (
        <ul className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-card">
          {apps.map((app) => (
            <li key={app.id} className="relative">
              <StatusRail status={app.status} />
              <Link
                href={`/dashboard/applications/${app.id}`}
                className="flex items-center gap-4 px-4 py-3 outline-none transition-colors hover:bg-surface-1 focus-visible:bg-surface-1 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/60"
              >
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-foreground">{app.name}</p>
                  <p className="mt-0.5 font-mono text-xs text-muted-foreground">
                    {app.cpu} vCPU · {app.memory} GB · :{app.port}
                  </p>
                </div>
                <div className="flex shrink-0 flex-wrap items-center justify-end gap-x-3 gap-y-1">
                  <StatusBadge status={app.status} />
                  <HealthBadge app={app} simulated={infra.is_mock} />
                </div>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
