import { Button } from '@/components/ui/button';
import { Trash2, Flame } from 'lucide-react';
import { Infrastructure } from '@/types/infrastructure';
import { SettingsGroup, SettingsRow } from './settings-primitives';

type DangerZoneGroupProps = {
  infra: Infrastructure;
  onCompleteExit: () => void;
  onDelete: () => void;
  onNuke: () => void;
};

export function DangerZoneGroup({ infra, onCompleteExit, onDelete, onNuke }: DangerZoneGroupProps) {
  return (
    <SettingsGroup title="Danger zone" tone="danger">
      {!infra.exited_at && (
        <SettingsRow
          tone="danger"
          title="Complete exit"
          description="Stops Launchpad deploying here and removes its custom domains. The apps and everything else in your account keep running."
          action={
            <Button variant="outline" size="sm" onClick={onCompleteExit}
              className="border-destructive/40 text-destructive hover:bg-destructive/10 hover:text-destructive">
              Complete exit
            </Button>
          }
        />
      )}
      <SettingsRow
        tone="danger"
        title="Delete infrastructure"
        description="Tears down all cloud resources Launchpad created. This can’t be undone."
        action={
          <Button variant="outline" size="sm" onClick={onDelete}
            className="border-destructive/40 text-destructive hover:bg-destructive/10 hover:text-destructive">
            <Trash2 className="size-3.5" /> Delete
          </Button>
        }
      />
      <SettingsRow
        tone="danger"
        title="Nuke infrastructure"
        description="Destroys everything: apps, databases (no snapshot), logs and all cloud resources. It does not refuse when apps or databases exist."
        action={
          <Button variant="outline" size="sm" onClick={onNuke}
            className="border-destructive/40 text-destructive hover:bg-destructive/10 hover:text-destructive">
            <Flame className="size-3.5" /> Nuke
          </Button>
        }
      />
    </SettingsGroup>
  );
}
