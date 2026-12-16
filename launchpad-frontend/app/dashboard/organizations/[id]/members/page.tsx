'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { notFound } from 'next/navigation';
import { LogOut, Pencil, Users } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { EmptyState } from '@/components/ui/empty-state';
import { PageHeader } from '@/components/layout/page-header';
import { ORGS_ENABLED } from '@/lib/orgs-enabled';
import { apiErrorMessage, organizationApi } from '@/lib/api/organizations';
import { useOrgStore } from '@/lib/store/org';
import { useAuthStore } from '@/lib/store/auth';
import { currentSessionClaims } from '@/lib/session-claims';
import { assignableRolesFor, canManageMember, ROLE_LABEL, roleCan } from '@/lib/org-matrix';
import { loginUrlWithNext } from '@/lib/post-login';
import type { OrgInvitation, OrgMember } from '@/types/organization';
import { ConfirmDialog } from './_components/confirm-dialog';
import { InviteSection } from './_components/invite-section';
import { MemberRow } from './_components/member-row';
import { RoleReference } from './_components/role-reference';
import { RenameDialog } from './_components/rename-dialog';
import { TransferDialog } from './_components/transfer-dialog';

export default function MembersPage() {
  if (!ORGS_ENABLED) notFound();
  return <Members />;
}

function Members() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const clearAuth = useAuthStore((s) => s.clearAuth);
  const orgs = useOrgStore((s) => s.orgs);
  const orgStatus = useOrgStore((s) => s.status);
  const loadOrgs = useOrgStore((s) => s.load);
  const org = useMemo(() => orgs.find((o) => o.id === id) ?? null, [orgs, id]);
  const myAccountId = useMemo(() => currentSessionClaims().accountId, []);

  const [members, setMembers] = useState<OrgMember[] | null>(null);
  const [membersError, setMembersError] = useState<string | null>(null);
  const [invitations, setInvitations] = useState<OrgInvitation[]>([]);

  const [renameOpen, setRenameOpen] = useState(false);
  const [removeTarget, setRemoveTarget] = useState<OrgMember | null>(null);
  const [leaveOpen, setLeaveOpen] = useState(false);
  const [transferOpen, setTransferOpen] = useState(false);

  const role = org?.role ?? null;
  const canManage = role ? roleCan(role, 'members_invite') : false;
  const canTransfer = role === 'owner' && org ? !org.is_personal : false;

  useEffect(() => {
    void loadOrgs();
  }, [loadOrgs]);

  const loadMembers = useCallback(async () => {
    try {
      setMembers(await organizationApi.members(id));
      setMembersError(null);
    } catch (err) {
      setMembers(null);
      setMembersError(apiErrorMessage(err, 'Failed to load members'));
    }
  }, [id]);

  const loadInvitations = useCallback(async () => {
    try {
      setInvitations(await organizationApi.invitations(id));
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Failed to load invitations'), { id: 'org-invitations-load' });
    }
  }, [id]);

  useEffect(() => {
    void loadMembers();
  }, [loadMembers]);

  useEffect(() => {
    if (canManage) void loadInvitations();
  }, [canManage, loadInvitations]);

  if (orgStatus === 'ready' && !org) {
    return (
      <EmptyState icon={Users} title="Organization not found" description="You are not a member of this organization." />
    );
  }

  const isSelf = (m: OrgMember) => !!myAccountId && m.account_id === myAccountId;

  return (
    <div className="space-y-8">
      <PageHeader
        title={org?.name ?? 'Members'}
        description={org ? `${org.is_personal ? 'Personal' : 'Team'} organization. You are ${ROLE_LABEL[org.role].toLowerCase()}.` : undefined}
        actions={
          <>
            {canManage && (
              <Button variant="outline" size="sm" onClick={() => setRenameOpen(true)}>
                <Pencil className="size-3.5" aria-hidden="true" /> Rename
              </Button>
            )}
            {role && role !== 'owner' && (
              <Button variant="outline" size="sm" onClick={() => setLeaveOpen(true)} className="text-destructive hover:text-destructive">
                <LogOut className="size-3.5" aria-hidden="true" /> Leave
              </Button>
            )}
          </>
        }
      />

      <section className="space-y-3">
        <div className="flex items-baseline justify-between gap-3">
          <h2 className="font-display text-lg font-semibold text-foreground">Members</h2>
          {members && <span className="text-xs tabular-nums text-muted-foreground">{members.length}</span>}
        </div>
        {members === null && !membersError ? (
          <div className="space-y-2">
            {Array.from({ length: 3 }).map((_, i) => (
              <Skeleton key={i} className="h-[62px] w-full rounded-lg" />
            ))}
          </div>
        ) : membersError ? (
          <div role="alert" className="flex flex-col items-center rounded-lg border border-destructive/30 bg-destructive-soft px-6 py-8 text-center">
            <p className="text-sm text-foreground">{membersError}</p>
            <Button variant="outline" size="sm" onClick={loadMembers} className="mt-4">Try again</Button>
          </div>
        ) : (
          <div className="panel divide-y divide-border overflow-hidden rounded-lg">
            {members!.map((m) => (
              <MemberRow
                key={m.id}
                member={m}
                self={isSelf(m)}
                roles={role ? assignableRolesFor(role) : []}
                canManage={!!role && canManageMember(role, m.role)}
                onChangeRole={async (next) => {
                  if (!m.account_id) return;
                  try {
                    await organizationApi.changeRole(id, m.account_id, next);
                    toast.success(`${m.display_name} is now ${ROLE_LABEL[next].toLowerCase()}`);
                  } catch (err) {
                    toast.error(apiErrorMessage(err, 'Failed to change role'));
                  }
                  await loadMembers();
                }}
                onRemove={() => setRemoveTarget(m)}
              />
            ))}
            {members!.length === 0 && (
              <p className="px-5 py-10 text-center text-sm text-muted-foreground">No members yet. Invite people by email below; each one gets the role you pick, enforced by the API.</p>
            )}
          </div>
        )}
        {canManage && members?.length === 1 && (
          <p className="text-xs text-muted-foreground px-1">It is just you so far. Invite teammates below; a developer can deploy and read logs, a viewer can only watch, an admin can also connect accounts and manage members.</p>
        )}
        {role === 'viewer' && (
          <p className="text-xs text-muted-foreground px-1">Emails are visible to owners, admins and developers only.</p>
        )}
      </section>

      {canManage && (
        <InviteSection orgId={id} roles={assignableRolesFor(role!)} invitations={invitations} onChanged={loadInvitations} />
      )}

      <RoleReference />

      {canTransfer && members && (
        <section className="space-y-3">
          <h2 className="font-display text-lg font-semibold text-foreground">Ownership</h2>
          <div className="flex flex-col gap-4 rounded-lg border border-destructive/30 bg-card p-5 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <p className="text-sm font-medium text-foreground">Transfer ownership</p>
              <p className="text-xs text-muted-foreground mt-0.5 max-w-md">
                Make another member the owner. You become an admin and must sign in again.
              </p>
            </div>
            <Button variant="outline" size="sm" onClick={() => setTransferOpen(true)} className="shrink-0 self-start text-destructive hover:text-destructive sm:self-auto">
              Transfer…
            </Button>
          </div>
        </section>
      )}

      {org && (
        <RenameDialog
          open={renameOpen}
          onOpenChange={setRenameOpen}
          orgId={id}
          current={org.name}
          onRenamed={() => loadOrgs(true)}
        />
      )}

      <ConfirmDialog
        open={!!removeTarget}
        onOpenChange={(o) => !o && setRemoveTarget(null)}
        title={`Remove ${removeTarget?.display_name ?? 'member'}?`}
        body="They lose access to this organization right away. Their sessions are signed out and any pending invitations to their email are cancelled."
        confirmLabel="Remove"
        onConfirm={async () => {
          if (!removeTarget?.account_id) return;
          await organizationApi.removeMember(id, removeTarget.account_id);
          toast.success('Member removed');
          setRemoveTarget(null);
          await loadMembers();
        }}
      />

      <ConfirmDialog
        open={leaveOpen}
        onOpenChange={setLeaveOpen}
        title={`Leave ${org?.name ?? 'this organization'}?`}
        body="You lose access to everything in it and are signed out on every device. You will need a new invitation to rejoin."
        confirmLabel="Leave"
        onConfirm={async () => {
          if (!myAccountId) throw new Error('Your session does not identify your account. Sign in again.');
          await organizationApi.removeMember(id, myAccountId);
          clearAuth();
          router.push('/login');
          toast.success('You left the organization');
        }}
      />

      {canTransfer && members && org && (
        <TransferDialog
          open={transferOpen}
          onOpenChange={setTransferOpen}
          orgId={id}
          orgName={org.name}
          candidates={members.filter((m) => m.role !== 'owner' && !!m.account_id)}
          onTransferred={() => {
            clearAuth();
            toast.success('Ownership transferred. Sign in again to continue.');
            router.push(loginUrlWithNext(`/dashboard/organizations/${id}/members`));
          }}
        />
      )}
    </div>
  );
}
