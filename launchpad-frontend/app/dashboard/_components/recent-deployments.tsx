import Link from 'next/link';
import { CircleCheck, CircleX, GitCommitHorizontal, RotateCcw } from 'lucide-react';
import { ProviderMark } from '@/components/provider-mark';
import { RelativeTime } from '@/components/ui/relative-time';
import { Skeleton } from '@/components/ui/skeleton';
import { providerOf } from '@/lib/cloud-providers';
import { cn } from '@/lib/utils';
import type { Infrastructure } from '@/types/infrastructure';
import type { Activity } from '../_lib/use-overview-data';

function shortRef(d: Activity['deployment']): string {
  if (d.commit_sha) return d.commit_sha.slice(0, 7);
  const tag = d.image_tag.split(':').pop() ?? d.image_tag;
  return tag.length > 12 ? tag.slice(0, 12) : tag;
}

export function RecentDeployments({ activity, infrastructures }: { activity: Activity[] | null; infrastructures: Infrastructure[] }) {
  const infraById = new Map(infrastructures.map((i) => [i.id, i]));

  if (activity === null) {
    return (
      <ul className="divide-y divide-border" role="status" aria-busy="true" aria-label="Loading deployments">
        {Array.from({ length: 4 }).map((_, i) => (
          <li key={i} className="flex items-center gap-3 px-4 py-3">
            <Skeleton className="size-4 rounded-full" />
            <div className="flex-1 space-y-1.5">
              <Skeleton className="h-3.5 w-28" />
              <Skeleton className="h-3 w-40" />
            </div>
          </li>
        ))}
      </ul>
    );
  }

  if (activity.length === 0) {
    return <p className="px-4 py-8 text-center text-sm text-muted-foreground">No deployments yet. They show up here as soon as an app ships.</p>;
  }

  return (
    <ol className="divide-y divide-border">
      {activity.map(({ deployment: d, app }) => {
        const infra = infraById.get(app.infrastructure_id);
        const ok = d.status === 'SUCCEEDED';
        const Icon = ok ? CircleCheck : CircleX;
        return (
          <li key={d.id}>
            <Link
              href={`/dashboard/applications/${app.id}`}
              className="flex items-center gap-3 px-4 py-2.5 outline-none transition-colors hover:bg-muted/40 focus-visible:bg-muted/40 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/60"
            >
              <Icon className={cn('size-4 shrink-0', ok ? 'text-success' : 'text-destructive')} aria-label={ok ? 'Succeeded' : 'Failed'} />
              <div className="min-w-0 flex-1">
                <p className="flex items-center gap-1.5 truncate text-sm text-foreground">
                  <span className="truncate font-medium">{app.name}</span>
                  {d.triggered_by === 'ROLLBACK' && (
                    <span className="inline-flex items-center gap-0.5 text-xs text-muted-foreground">
                      <RotateCcw className="size-3" aria-hidden="true" /> rollback
                    </span>
                  )}
                </p>
                <p className="mt-0.5 flex items-center gap-1.5 text-xs text-muted-foreground">
                  {infra && <ProviderMark provider={providerOf(infra)} size={12} />}
                  <span className="truncate">{infra?.name ?? 'Unknown infrastructure'}</span>
                  <span aria-hidden="true">·</span>
                  <GitCommitHorizontal className="size-3 shrink-0" aria-hidden="true" />
                  <span className="font-mono">{shortRef(d)}</span>
                </p>
              </div>
              <RelativeTime value={d.created_at} className="shrink-0 text-xs tabular-nums text-muted-foreground" />
            </Link>
          </li>
        );
      })}
    </ol>
  );
}
