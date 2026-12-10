'use client';

import { Moon, PlayCircle, RefreshCw, Sun, Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Application } from '@/types/application';
import { applicationApi } from '@/lib/api/applications';
import { PendingAction } from '../_lib/types';

interface Props {
  app: Application;
  appId: string;
  canDeployNow: boolean;
  canRollbackRole: boolean;
  hasRollbackAccess: boolean;
  canDeleteApp: boolean;
  actionLoading: boolean;
  pendingAction: PendingAction;
  onAction: (fn: () => Promise<void>, successMsg: string, key?: PendingAction) => Promise<void>;
  onDelete: () => void;
}

export function ActionBar({
  app,
  appId,
  canDeployNow,
  canRollbackRole,
  hasRollbackAccess,
  canDeleteApp,
  actionLoading,
  pendingAction,
  onAction,
  onDelete,
}: Props) {
  return (
    <div className="flex flex-wrap gap-2">
      {canDeployNow && app.status === 'ACTIVE' && !app.is_sleeping && (
        <>
          {!app.infrastructure_exited && (
            <Button size="sm" onClick={() => onAction(() => applicationApi.deploy(appId), 'Redeployment queued.', 'deploy')} disabled={actionLoading}>
              <RefreshCw className={`size-3.5 ${pendingAction === 'deploy' ? 'animate-spin' : ''}`} /> {pendingAction === 'deploy' ? 'Queuing…' : 'Redeploy'}
            </Button>
          )}
          {!app.infrastructure_exited && (
            <Button variant="outline" size="sm"
              onClick={() => onAction(() => applicationApi.sleep(appId), 'Application sleeping', 'sleep')} disabled={actionLoading}>
              <Moon className="size-3.5" /> {pendingAction === 'sleep' ? 'Sleeping…' : 'Sleep'}
            </Button>
          )}
        </>
      )}
      {canDeployNow && app.is_sleeping && !app.infrastructure_exited && (
        <Button size="sm" onClick={() => onAction(() => applicationApi.wake(appId), 'Application waking up', 'wake')} disabled={actionLoading}>
          <Sun className="size-3.5" /> {pendingAction === 'wake' ? 'Waking…' : 'Wake up'}
        </Button>
      )}
      {canDeployNow && app.status === 'FAILED' && !app.infrastructure_exited && (
        <Button size="sm" onClick={() => onAction(() => applicationApi.deploy(appId), 'Retry queued', 'retry')} disabled={actionLoading}>
          <RefreshCw className={`size-3.5 ${pendingAction === 'retry' ? 'animate-spin' : ''}`} /> {pendingAction === 'retry' ? 'Queuing…' : 'Retry'}
        </Button>
      )}
      {app.auto_deploy_paused && canRollbackRole && hasRollbackAccess && !app.infrastructure_exited && (
        <Button variant="outline" size="sm"
          onClick={() => onAction(() => applicationApi.resumeAutoDeploy(appId), 'Auto-deploy resumed. The next push will deploy.')} disabled={actionLoading}>
          <PlayCircle className="size-3.5" /> Resume auto-deploy on push
        </Button>
      )}
      {canDeleteApp && (
        <Button variant="destructive" size="sm" className="ml-auto"
          onClick={() => onDelete()} disabled={actionLoading}>
          <Trash2 className="size-3.5" /> Delete
        </Button>
      )}
    </div>
  );
}
