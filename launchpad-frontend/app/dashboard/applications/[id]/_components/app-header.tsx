'use client';

import { Pencil, Pin } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { StatusBadge } from '@/components/ui/status-badge';
import { Application } from '@/types/application';

interface Props {
  app: Application;
  displayStatus: string;
  canEdit: boolean;
  onEdit: () => void;
}

export function AppHeader({ app, displayStatus, canEdit, onEdit }: Props) {
  return (
    <div className="flex items-start justify-between gap-4">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <h1 className="truncate text-xl font-semibold tracking-tight text-foreground">{app.name}</h1>
          <StatusBadge status={displayStatus} />
          {app.auto_deploy_paused && (
            <span className="inline-flex items-center gap-1 rounded-md border border-warning/30 bg-warning/10 px-1.5 py-0.5 text-xs text-foreground">
              <Pin className="size-3 text-warning" />
              Pinned
            </span>
          )}
        </div>
        {app.description && <p className="mt-1.5 text-sm text-muted-foreground">{app.description}</p>}
      </div>
      {canEdit && !app.infrastructure_exited && (
        <Button variant="outline" size="sm" onClick={() => onEdit()}>
          <Pencil className="size-3.5" /> Edit
        </Button>
      )}
    </div>
  );
}
