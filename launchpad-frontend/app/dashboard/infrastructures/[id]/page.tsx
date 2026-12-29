'use client';

import { Suspense, useEffect, useState } from 'react';
import { useRouter, useParams, useSearchParams } from 'next/navigation';
import { buttonVariants } from '@/components/ui/button-variants';
import Link from 'next/link';
import { AppWindow } from 'lucide-react';
import { Breadcrumbs } from '@/components/ui/breadcrumbs';
import { EmptyState } from '@/components/ui/empty-state';
import { useAuthStore } from '@/lib/store/auth';
import { useOrgRole } from '@/lib/use-org-role';
import { toast } from 'sonner';
import { DatabasesSection } from '@/components/databases-section';
import { ProvisioningLogsPanel } from '@/components/provisioning-logs-panel';
import { CostsPanel } from '@/components/costs-panel';
import { PolicyRefreshDialog } from '@/components/policy-refresh-dialog';
import { CfnRefreshDialog } from '@/components/cfn-refresh-dialog';
import { NukeInfrastructureDialog } from '@/components/nuke-infrastructure-dialog';
import { getPolicyState } from './_lib/policy-state';
import { useInfrastructureData } from './_lib/use-infrastructure-data';
import { useProvisioningError } from './_lib/use-provisioning-error';
import { useSetupCommand } from './_lib/use-setup-command';
import { useCostHints } from './_lib/use-cost-hints';
import { useConsentOutcome } from './_lib/use-consent-outcome';
import { useInfraExports } from './_lib/use-infra-exports';
import { useCompleteExit } from './_lib/use-complete-exit';
import { useProvisioningActions } from './_lib/use-provisioning-actions';
import { useInfraSettingsActions } from './_lib/use-infra-settings-actions';
import { InfrastructureLoadingSkeleton } from './_components/loading-skeleton';
import { InfraHeader } from './_components/infra-header';
import { ProvisioningProgress, provisioningInFlight } from './_components/provisioning-progress';
import { InfraSummary } from './_components/infra-summary';
import { CostHints } from './_components/cost-hints';
import { TtlPanel } from './_components/ttl-panel';
import { YourCloudCard } from './_components/your-cloud-card';
import { ConnectionPanel } from './_components/connection-panel';
import { ApplicationsSection } from './_components/applications-section';
import { SettingsSheet } from './_components/settings-sheet';
import { isCfnManaged } from './_components/settings-permissions-group';
import { DeleteInfraDialog } from './_components/delete-infra-dialog';
import { SetupCommandDialog } from './_components/setup-command-dialog';
import { adapterFor } from '@/lib/providers';
import { ExitExportDialog } from './_components/exit-export-dialog';
import { CompleteExitDialog } from './_components/complete-exit-dialog';
import { InviteUserDialog } from './_components/invite-user-dialog';

export default function InfrastructureDetailPage() {
  return (
    <Suspense>
      <InfrastructureDetailPageInner />
    </Suspense>
  );
}

function InfrastructureDetailPageInner() {
  const router = useRouter();
  const params = useParams();
  useConsentOutcome();
  const id = params.id as string;
  const user = useAuthStore((s) => s.user);

  const { infra, apps, loading, loadData } = useInfrastructureData(id);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const searchParams = useSearchParams();
  // The Your cloud findings link a Launchpad-managed row straight to the teardown flow.
  const [nukeOpen, setNukeOpen] = useState(searchParams.get('action') === 'delete-everything');
  const [refreshPolicyOpen, setRefreshPolicyOpen] = useState(false);
  const [cfnRefreshOpen, setCfnRefreshOpen] = useState(false);
  const [inviteOpen, setInviteOpen] = useState(false);

  const orgRole = useOrgRole();
  const isSuperAdmin = user?.role === 'super_admin';
  const canDeploy = orgRole.allow('deploy', isSuperAdmin || user?.role === 'admin');

  const legacyIsOwner = isSuperAdmin && infra?.user_id === user?.id;
  const isOwner = orgRole.allow('manage_infrastructure', legacyIsOwner);
  const canSeeCosts = orgRole.allow('costs', legacyIsOwner);
  const canManageDatabases = orgRole.allow('databases', legacyIsOwner);

  const canSetTtl = orgRole.allow('delete_infrastructure', legacyIsOwner);
  const costHints = useCostHints(id, infra?.status === 'ACTIVE');

  const provisioningError = useProvisioningError(id, isOwner, infra?.status);
  const policyState = getPolicyState(infra);
  const settingsActions = useInfraSettingsActions(id, infra, loadData);
  const exports = useInfraExports(id);
  const completeExit = useCompleteExit(id, loadData);
  const setup = useSetupCommand(id);
  const provisioning = useProvisioningActions(id, loadData);

  const handleNuked = () => {
    toast.success('Everything is deleted.');
    router.push('/dashboard/infrastructures');
  };

  if (loading) return <InfrastructureLoadingSkeleton />;

  if (!infra) return (
    <EmptyState
      icon={AppWindow}
      title="Infrastructure not found"
      description="It may have been deleted, or you may not have access to it."
      action={<Link href="/dashboard/infrastructures" className={buttonVariants({ variant: 'outline' })}>Back to infrastructure</Link>}
    />
  );

  const inFlight = provisioningInFlight(infra);

  return (
    <div className="reveal space-y-6">
      <Breadcrumbs items={[{ label: 'Infrastructure', href: '/dashboard/infrastructures' }, { label: infra.name }]} />

      <InfraHeader
        infra={infra}
        canReprovision={orgRole.allow('manage_infrastructure', isSuperAdmin)}
        reprovisioning={provisioning.reprovisioning}
        onReprovision={provisioning.handleReprovision}
        canInvite={isSuperAdmin && !orgRole.enabled}
        onInvite={() => setInviteOpen(true)}
        onOpenSettings={() => setSettingsOpen(true)}
      />

      <ProvisioningProgress
        infra={infra}
        isOwner={isOwner}
        userEmail={user?.email}
        provisioningError={provisioningError}
        reissuingToken={setup.reissuingToken}
        onShowSetupCommand={setup.handleShowSetupCommand}
        verifyingCfn={provisioning.verifyingCfn}
        onCfnVerify={provisioning.handleCfnVerify}
        policyState={policyState}
        onRefreshPermissions={() => (isCfnManaged(infra) ? setCfnRefreshOpen(true) : setRefreshPolicyOpen(true))}
        canReprovision={orgRole.allow('manage_infrastructure', isSuperAdmin)}
        reprovisioning={provisioning.reprovisioning}
        onReprovision={provisioning.handleReprovision}
      />

      <InfraSummary infra={infra} />

      <CostHints hints={costHints} simulated={!!infra.is_mock} canDelete={isOwner} onDeleteEverything={() => setNukeOpen(true)} />

      {!infra.exited_at && infra.status !== 'DESTROYING' && infra.status !== 'DESTROYED' && (
        <TtlPanel infraId={id} expiresAt={infra.expires_at} canManage={canSetTtl} onChanged={loadData} />
      )}

      {infra.is_cloud_authenticated && !infra.exited_at && <YourCloudCard infra={infra} />}

      <ConnectionPanel infra={infra} isOwner={isOwner} onReconnect={setup.handleShowSetupCommand} reconnecting={setup.reissuingToken} />

      <ApplicationsSection infra={infra} infraId={id} apps={apps} canDeploy={canDeploy} />

      <DatabasesSection infraId={id} cloudProvider={infra.cloud_provider} computeType={infra.compute_type} simulated={infra.is_mock} environmentActive={infra.status === 'ACTIVE'} canManage={canManageDatabases} />

      {canSeeCosts && <CostsPanel infraId={id} connected={infra.is_cloud_authenticated} cloudProvider={infra.cloud_provider} />}

      {isOwner && !inFlight && infra.status !== 'ERROR' && <ProvisioningLogsPanel infraId={id} status={infra.status} connected={infra.is_cloud_authenticated} />}

      <SettingsSheet
        open={settingsOpen}
        onOpenChange={setSettingsOpen}
        infra={infra}
        isOwner={isOwner}
        orgRole={orgRole}
        policyState={policyState}
        editingName={settingsActions.editingName}
        setEditingName={settingsActions.setEditingName}
        infraName={settingsActions.infraName}
        setInfraName={settingsActions.setInfraName}
        savingName={settingsActions.savingName}
        onRename={settingsActions.handleRenameInfra}
        onRefreshCfn={() => setCfnRefreshOpen(true)}
        onRefreshPolicy={() => setRefreshPolicyOpen(true)}
        downloadingEvidence={exports.downloadingEvidence}
        onDownloadEvidence={exports.handleDownloadEvidencePack}
        onExportExit={() => exports.setExitExportOpen(true)}
        removingUserId={settingsActions.removingUserId}
        onRemoveUser={settingsActions.handleRemoveUser}
        onCompleteExit={() => completeExit.setCompleteExitOpen(true)}
        onDelete={() => settingsActions.setDeleteOpen(true)}
        onNuke={() => setNukeOpen(true)}
      />

      <DeleteInfraDialog
        open={settingsActions.deleteOpen}
        onOpenChange={settingsActions.setDeleteOpen}
        infraName={infra.name}
        cloudProvider={infra.cloud_provider}
        deleting={settingsActions.deleting}
        onConfirm={settingsActions.handleDeleteInfra}
      />

      <NukeInfrastructureDialog
        open={nukeOpen && isOwner}
        onOpenChange={setNukeOpen}
        infraId={id}
        infraName={infra.name}
        cloudProvider={infra.cloud_provider}
        onNuked={handleNuked}
      />

      <SetupCommandDialog
        setupCommand={setup.setupCommand}
        copied={setup.setupCommandCopied}
        infraCode={infra.code}
        cloudProvider={infra.cloud_provider}
        onClose={setup.closeSetupCommand}
        onCopy={setup.copySetupCommand}
        onConnectMode={setup.setConnectMode}
      />

      <ExitExportDialog
        open={exports.exitExportOpen}
        onOpenChange={exports.setExitExportOpen}
        infraName={infra.name}
        contents={adapterFor(infra.cloud_provider).exports.exitContents}
        downloading={exports.downloadingExitExport}
        onDownload={exports.handleDownloadExitExport}
      />

      <CompleteExitDialog
        open={completeExit.completeExitOpen}
        onOpenChange={completeExit.setCompleteExitOpen}
        infraName={infra.name}
        completing={completeExit.completingExit}
        onConfirm={completeExit.handleCompleteExit}
      />

      <InviteUserDialog open={inviteOpen} onOpenChange={setInviteOpen} infraId={id} onInvited={loadData} />

      <PolicyRefreshDialog open={refreshPolicyOpen} onOpenChange={setRefreshPolicyOpen} infraId={id} cloudProvider={infra.cloud_provider} />
      <CfnRefreshDialog open={cfnRefreshOpen} onOpenChange={setCfnRefreshOpen} infraId={id} />
    </div>
  );
}
