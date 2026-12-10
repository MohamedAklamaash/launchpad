import Link from 'next/link';
import { buttonVariants } from '@/components/ui/button-variants';
import { Trash2, User } from 'lucide-react';
import { cn } from '@/lib/utils';
import { Infrastructure, InvitedUserSummary } from '@/types/infrastructure';
import { useOrgRole } from '@/lib/use-org-role';
import { ROLE_COLORS } from '../_lib/constants';
import { SettingsGroup, SettingsRow } from './settings-primitives';

type AccessGroupProps = {
  infra: Infrastructure;
  isOwner: boolean;
  orgRole: ReturnType<typeof useOrgRole>;
  removingUserId: string | null;
  onRemoveUser: (user: InvitedUserSummary) => void;
};

export function AccessGroup({ infra, isOwner, orgRole, removingUserId, onRemoveUser }: AccessGroupProps) {
  if (orgRole.enabled) {
    if (!orgRole.org) return null;
    return (
      <SettingsGroup title="Access">
        <SettingsRow
          title="Members"
          description={<>Everyone in <span className="text-foreground">{orgRole.org.name}</span> can reach this infrastructure, with the role they hold in the organization.</>}
          action={
            <Link href={`/dashboard/organizations/${orgRole.org.id}/members`} className={buttonVariants({ variant: 'outline', size: 'sm' })}>
              Manage
            </Link>
          }
        />
      </SettingsGroup>
    );
  }

  return (
    <SettingsGroup title={`Users (${infra.invited_users?.length ?? 0})`}>
      {!infra.invited_users || infra.invited_users.length === 0 ? (
        <p className="px-1 text-xs text-muted-foreground">Nobody has been invited yet.</p>
      ) : (
        <ul className="divide-y divide-border rounded-lg border border-border bg-surface-1">
          {infra.invited_users.map((u) => (
            <li key={u.id} className="flex items-center justify-between gap-3 px-4 py-2.5">
              <div className="flex min-w-0 items-center gap-3">
                <span className="flex size-7 shrink-0 items-center justify-center rounded-full border border-border bg-surface-3">
                  <User className="size-3 text-muted-foreground" />
                </span>
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium text-foreground">{u.user_name}</p>
                  <p className="truncate text-xs text-muted-foreground">{u.email}</p>
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-3">
                <span className={cn('text-xs', ROLE_COLORS[u.role] ?? 'text-muted-foreground')}>{u.role}</span>
                {isOwner && (
                  <button
                    aria-label={`Remove ${u.user_name}`}
                    onClick={() => onRemoveUser(u)}
                    disabled={removingUserId === u.id}
                    className="rounded-sm text-muted-foreground transition-colors hover:text-destructive disabled:opacity-40"
                  >
                    <Trash2 className="size-3.5" />
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </SettingsGroup>
  );
}
