import Link from 'next/link';
import { buttonVariants } from '@/components/ui/button-variants';
import { Notice } from '@/components/ui/notice';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { InfraMeta } from '@/components/infra-meta';
import { provisionMinutes, statusOf } from '@/lib/cloud-providers';
import { STATUS_NOTES } from '@/lib/providers/status';
import type { Waiting } from '@/lib/deploy-plan';
import type { Infrastructure } from '@/types/infrastructure';

interface Props {
  eligible: Infrastructure[];
  selected?: Infrastructure;
  all: Infrastructure[] | null;
  waiting: Waiting | null;
  connectHref: string;
  onSelect: (id: string) => void;
}

function Waits({ waiting, infra, connectHref }: { waiting: Waiting | null; infra?: Infrastructure; connectHref: string }) {
  const link = (href: string, label: string) => <Link href={href} className={buttonVariants({ size: 'sm', variant: 'outline' })}>{label}</Link>;
  if (!waiting || !infra) {
    return (
      <Notice title="Connect a cloud account to deploy"
        action={link(connectHref, 'Connect a cloud account')}>
        Apps run in your own cloud account. Connecting one takes a few minutes, and your repository choice here is kept.
      </Notice>
    );
  }
  const href = `/dashboard/infrastructures/${infra.id}`;
  if (waiting.reason === 'run-setup') {
    return <Notice title={`Finish connecting ${infra.name}`} action={link(href, 'Open setup command')}>Run the setup command in your cloud account. Deploy unlocks as soon as it reports back.</Notice>;
  }
  if (waiting.reason === 'error') {
    return <Notice tone="warning" title={`${infra.name} needs attention`} action={link(href, 'Open infrastructure')}>Its setup stopped. Fix it there, or connect another account.</Notice>;
  }
  const minutes = provisionMinutes(infra.compute_type);
  return (
    <Notice title={`${infra.name} is being set up`}>
      {minutes ? `Usually ${minutes} minutes.` : 'This takes a few minutes.'} Deploy unlocks on its own when it is ready; this page checks every few seconds.
    </Notice>
  );
}

/** The deploy target: the one account, a compact picker when there are several, or what to do to get one. */
export function RunsOn({ eligible, selected, all, waiting, connectHref, onSelect }: Props) {
  if (all === null) return <span className="text-muted-foreground">Checking your accounts…</span>;
  if (eligible.length === 0) {
    const infra = waiting ? all.find((i) => i.id === waiting.id) : undefined;
    return <Waits waiting={waiting} infra={infra} connectHref={connectHref} />;
  }
  const status = selected ? statusOf(selected) : 'ga';
  return (
    <div className="space-y-1.5">
      {eligible.length > 1 ? (
        <Select value={selected?.id ?? ''} onValueChange={(v) => v && onSelect(v)}>
          <SelectTrigger id="app-infrastructure" aria-label="Deploy to" className="w-full">
            <SelectValue placeholder="Select infrastructure">{selected?.name}</SelectValue>
          </SelectTrigger>
          <SelectContent>
            {eligible.map((i) => (
              <SelectItem key={i.id} value={i.id}>
                <span className="flex items-center gap-2">{i.name} <InfraMeta infra={i} showRegion={false} /></span>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      ) : (
        <span className="block truncate">{selected?.name}</span>
      )}
      {selected && <InfraMeta infra={selected} />}
      {status !== 'ga' && <p className="text-xs text-muted-foreground">{STATUS_NOTES[status]}</p>}
    </div>
  );
}
