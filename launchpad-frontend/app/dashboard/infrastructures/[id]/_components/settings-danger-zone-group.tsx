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
          description="Launchpad stops deploying here and removes the custom domains it set up. Your apps, databases, URLs and everything else in your account keep running and keep billing; you manage them yourself from then on. Download the exit export first."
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
        description="Terraform destroys what Launchpad created here: network, load balancer, cluster, registry, builder, apps and their URLs. Managed databases take a final snapshot first. Billing for these resources stops. Resources you created yourself are not touched. Refused while apps or databases exist."
        action={
          <Button variant="outline" size="sm" onClick={onDelete}
            className="border-destructive/40 text-destructive hover:bg-destructive/10 hover:text-destructive">
            <Trash2 className="size-3.5" /> Delete
          </Button>
        }
      />
      <SettingsRow
        tone="danger"
        title="Delete everything"
        description="Destroys everything Launchpad created, including apps, databases without a snapshot, logs and images. Does not refuse when apps or databases exist. For an infrastructure you want gone no matter what."
        action={
          <Button variant="outline" size="sm" onClick={onNuke}
            className="border-destructive/40 text-destructive hover:bg-destructive/10 hover:text-destructive">
            <Flame className="size-3.5" /> Delete everything
          </Button>
        }
      />
    </SettingsGroup>
  );
}
