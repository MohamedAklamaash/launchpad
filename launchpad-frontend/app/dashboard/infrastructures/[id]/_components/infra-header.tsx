import { Button } from '@/components/ui/button';
import { StatusBadge } from '@/components/ui/status-badge';
import { cn } from '@/lib/utils';
import { RefreshCw, UserPlus, Settings } from 'lucide-react';
import { Infrastructure } from '@/types/infrastructure';
import { InfraMeta } from '@/components/infra-meta';

type InfraHeaderProps = {
  infra: Infrastructure;
  canReprovision: boolean;
  reprovisioning: boolean;
  onReprovision: () => void;
  canInvite: boolean;
  onInvite: () => void;
  onOpenSettings: () => void;
};

export function InfraHeader({ infra, canReprovision, reprovisioning, onReprovision, canInvite, onInvite, onOpenSettings }: InfraHeaderProps) {
  return (
    <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0 space-y-2">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <h1 className="truncate text-2xl font-semibold text-foreground">{infra.name}</h1>
          <StatusBadge status={infra.status} />
          {infra.is_mock && (
            <span className="rounded-md border border-border px-1.5 py-0.5 text-xs text-muted-foreground">Mock</span>
          )}
        </div>
        <InfraMeta infra={infra} />
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-2">
        {canReprovision && (infra.status === 'ERROR' || infra.status === 'DESTROYED' || infra.status === 'PENDING') && (
          <Button variant="outline" size="sm" onClick={onReprovision} disabled={reprovisioning}>
            <RefreshCw className={cn('size-3.5', reprovisioning && 'animate-spin')} /> Reprovision
          </Button>
        )}
        {canInvite && (
          <Button variant="outline" size="sm" onClick={onInvite}>
            <UserPlus className="size-3.5" /> Invite
          </Button>
        )}
        <Button variant="outline" size="sm" onClick={onOpenSettings}>
          <Settings className="size-3.5" /> Settings
        </Button>
      </div>
    </div>
  );
}
