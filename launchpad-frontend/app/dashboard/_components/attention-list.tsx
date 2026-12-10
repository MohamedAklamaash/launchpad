import Link from 'next/link';
import { ChevronRight, CircleAlert, Clock } from 'lucide-react';
import { ProviderMark } from '@/components/provider-mark';
import { providerOf } from '@/lib/cloud-providers';
import { cn } from '@/lib/utils';
import type { Application } from '@/types/application';
import type { Infrastructure } from '@/types/infrastructure';

interface AttentionItem {
  key: string;
  href: string;
  name: string;
  reason: string;
  severity: 'error' | 'waiting';
  context: Infrastructure | undefined;
}

export function attentionItems(infrastructures: Infrastructure[], apps: Application[] | null): AttentionItem[] {
  const infraById = new Map(infrastructures.map((i) => [i.id, i]));
  const items: AttentionItem[] = [];
  for (const infra of infrastructures) {
    if (infra.status === 'ERROR') {
      items.push({ key: infra.id, href: `/dashboard/infrastructures/${infra.id}`, name: infra.name, reason: 'Provisioning failed', severity: 'error', context: undefined });
    } else if (infra.status === 'PENDING' && !infra.is_cloud_authenticated) {
      items.push({ key: infra.id, href: `/dashboard/infrastructures/${infra.id}`, name: infra.name, reason: 'Waiting for the onboarding script', severity: 'waiting', context: undefined });
    }
  }
  for (const app of apps ?? []) {
    if (app.status === 'FAILED') {
      items.push({ key: app.id, href: `/dashboard/applications/${app.id}`, name: app.name, reason: 'Last deploy failed', severity: 'error', context: infraById.get(app.infrastructure_id) });
    }
  }
  return items.sort((a, b) => (a.severity === b.severity ? 0 : a.severity === 'error' ? -1 : 1));
}

export function AttentionList({ items }: { items: AttentionItem[] }) {
  const failing = items.some((i) => i.severity === 'error');
  return (
    <section aria-labelledby="attention-title" className="overflow-hidden rounded-lg border border-border bg-card">
      <h2 id="attention-title" className="flex items-center gap-2 border-b border-border px-4 py-2.5 text-sm font-medium text-foreground">
        Needs attention
        <span
          className={cn(
            'rounded-sm px-1.5 font-mono text-2xs leading-5 tabular-nums',
            failing ? 'bg-destructive-soft text-destructive' : 'bg-warning-soft text-warning',
          )}
        >{items.length}</span>
      </h2>
      <ul className="divide-y divide-border">
        {items.map((item) => {
          const Icon = item.severity === 'error' ? CircleAlert : Clock;
          return (
            <li key={item.key}>
              <Link
                href={item.href}
                className="group flex items-center gap-3 px-4 py-2.5 outline-none transition-colors hover:bg-muted/40 focus-visible:bg-muted/40 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/60"
              >
                <Icon className={cn('size-4 shrink-0', item.severity === 'error' ? 'text-destructive' : 'text-warning')} aria-hidden="true" />
                <span className="min-w-0 flex-1 sm:flex sm:items-center sm:gap-3">
                  <span className="block truncate text-sm font-medium text-foreground">{item.name}</span>
                  <span className="block truncate text-xs text-muted-foreground">{item.reason}</span>
                </span>
                {item.context && (
                  <span className="hidden items-center gap-1.5 text-xs text-muted-foreground sm:inline-flex">
                    <ProviderMark provider={providerOf(item.context)} size={14} />
                    {item.context.name}
                  </span>
                )}
                <ChevronRight className="size-4 shrink-0 text-faint transition-transform duration-(--duration-fast) group-hover:translate-x-0.5" aria-hidden="true" />
              </Link>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
