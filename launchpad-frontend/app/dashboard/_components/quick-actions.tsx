import Link from 'next/link';
import { ArrowUpRight, BookOpen, Rocket, Server, Users } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';

export interface QuickAction {
  href: string;
  label: string;
  hint: string;
  icon: LucideIcon;
}

export function buildQuickActions(opts: { canDeploy: boolean; canCreateInfra: boolean; membersHref?: string }): QuickAction[] {
  const actions: QuickAction[] = [];
  if (opts.canDeploy) actions.push({ href: '/dashboard/applications/new', label: 'Deploy an application', hint: 'From a GitHub repository', icon: Rocket });
  if (opts.canCreateInfra) actions.push({ href: '/dashboard/infrastructures/new', label: 'Connect a cloud account', hint: 'One script, run in your cloud shell', icon: Server });
  if (opts.membersHref) actions.push({ href: opts.membersHref, label: 'Invite teammates', hint: 'Roles per organization', icon: Users });
  actions.push({ href: '/docs/quickstart', label: 'Read the quickstart', hint: 'Sign in to first deploy', icon: BookOpen });
  return actions;
}

export function QuickActions({ actions }: { actions: QuickAction[] }) {
  return (
    <ul className="divide-y divide-border">
      {actions.map(({ href, label, hint, icon: Icon }) => (
        <li key={href}>
          <Link
            href={href}
            className="group flex items-center gap-3 px-4 py-2.5 outline-none transition-colors hover:bg-muted/40 focus-visible:bg-muted/40 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/60"
          >
            <span className="flex size-7 shrink-0 items-center justify-center rounded-md border border-border bg-surface-1 text-muted-foreground transition-colors group-hover:text-foreground">
              <Icon className="size-3.5" aria-hidden="true" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm text-foreground">{label}</span>
              <span className="block truncate text-xs text-muted-foreground">{hint}</span>
            </span>
            <ArrowUpRight className="size-3.5 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100" aria-hidden="true" />
          </Link>
        </li>
      ))}
    </ul>
  );
}
