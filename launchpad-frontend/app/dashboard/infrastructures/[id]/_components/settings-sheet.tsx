import { Button } from '@/components/ui/button';
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
import { Download } from 'lucide-react';
import { Infrastructure, InvitedUserSummary } from '@/types/infrastructure';
import { useOrgRole } from '@/lib/use-org-role';
import { adapterFor } from '@/lib/providers';
import { PolicyState } from '../_lib/policy-state';
import { SettingsGroup, SettingsRow } from './settings-primitives';
import { DetailsGroup } from './settings-details-group';
import { AwsPermissionsGroup } from './settings-aws-permissions-group';
import { AccessGroup } from './settings-access-group';
import { DangerZoneGroup } from './settings-danger-zone-group';

type SettingsSheetProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  infra: Infrastructure;
  isOwner: boolean;
  orgRole: ReturnType<typeof useOrgRole>;
  policyState: PolicyState;
  editingName: boolean;
  setEditingName: (editing: boolean) => void;
  infraName: string;
  setInfraName: (name: string) => void;
  savingName: boolean;
  onRename: () => void;
  onRefreshCfn: () => void;
  onRefreshPolicy: () => void;
  downloadingEvidence: boolean;
  onDownloadEvidence: () => void;
  onExportExit: () => void;
  removingUserId: string | null;
  onRemoveUser: (user: InvitedUserSummary) => void;
  onCompleteExit: () => void;
  onDelete: () => void;
  onNuke: () => void;
};

export function SettingsSheet({
  open, onOpenChange, infra, isOwner, orgRole, policyState,
  editingName, setEditingName, infraName, setInfraName, savingName, onRename,
  onRefreshCfn, onRefreshPolicy, downloadingEvidence, onDownloadEvidence, onExportExit,
  removingUserId, onRemoveUser, onCompleteExit, onDelete, onNuke,
}: SettingsSheetProps) {
  const features = adapterFor(infra.cloud_provider).features;
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="w-full overflow-y-auto sm:w-[480px] sm:max-w-[640px]">
        <SheetHeader className="mb-2">
          <SheetTitle className="text-base font-semibold">Settings</SheetTitle>
        </SheetHeader>

        <div className="space-y-6 px-4 pb-6">
          <DetailsGroup
            infra={infra}
            isOwner={isOwner}
            editingName={editingName}
            setEditingName={setEditingName}
            infraName={infraName}
            setInfraName={setInfraName}
            savingName={savingName}
            onRename={onRename}
          />

          {isOwner && infra.is_cloud_authenticated && features.policyRefresh && (
            <AwsPermissionsGroup
              infra={infra}
              policyState={policyState}
              onRefreshCfn={onRefreshCfn}
              onRefreshPolicy={onRefreshPolicy}
            />
          )}

          {isOwner && features.evidencePack && (
            <SettingsGroup title="Evidence">
              <SettingsRow
                title="Evidence pack"
                description="What Launchpad can do in your account, what it actually has, and where they differ."
                action={
                  <Button variant="outline" size="sm" onClick={onDownloadEvidence} disabled={downloadingEvidence}>
                    <Download className="size-3.5" /> {downloadingEvidence ? 'Preparing…' : 'Download'}
                  </Button>
                }
              />
            </SettingsGroup>
          )}

          {isOwner && !infra.exited_at && features.exitExport && (
            <SettingsGroup title="Continuity">
              <SettingsRow
                title="Exit export"
                description="A read-only handover archive: inventory, revocation steps, Terraform and CI seed."
                action={
                  <Button variant="outline" size="sm" onClick={onExportExit}>
                    <Download className="size-3.5" /> Export
                  </Button>
                }
              />
            </SettingsGroup>
          )}

          {infra.exited_at && (
            <SettingsGroup title="Continuity">
              <SettingsRow
                title="Exited"
                description={<>This infrastructure exited on {new Date(infra.exited_at).toLocaleString()}. Platform hostnames no longer resolve.</>}
                action={null}
              />
            </SettingsGroup>
          )}

          <AccessGroup
            infra={infra}
            isOwner={isOwner}
            orgRole={orgRole}
            removingUserId={removingUserId}
            onRemoveUser={onRemoveUser}
          />

          {isOwner && (
            <DangerZoneGroup
              infra={infra}
              onCompleteExit={onCompleteExit}
              onDelete={onDelete}
              onNuke={onNuke}
            />
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}
