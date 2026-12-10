'use client';

import { useState } from 'react';
import { format } from 'date-fns';
import { UserPlus, X } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { apiErrorMessage, organizationApi } from '@/lib/api/organizations';
import { ROLE_LABEL } from '@/lib/org-matrix';
import type { AssignableRole, OrgInvitation } from '@/types/organization';
import { ROLE_HINT } from '../_lib/role-hint';

export function InviteSection({
  orgId,
  roles,
  invitations,
  onChanged,
}: {
  orgId: string;
  roles: readonly AssignableRole[];
  invitations: OrgInvitation[];
  onChanged: () => Promise<void>;
}) {
  const [email, setEmail] = useState('');
  const [role, setRole] = useState<AssignableRole>('developer');
  const [sending, setSending] = useState(false);
  const [revoking, setRevoking] = useState<string | null>(null);

  const send = async (e: React.FormEvent) => {
    e.preventDefault();
    setSending(true);
    try {
      await organizationApi.invite(orgId, email.trim(), role);
      toast.success(`Invitation sent to ${email.trim()}`);
      setEmail('');
      await onChanged();
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Failed to send invitation'));
    } finally {
      setSending(false);
    }
  };

  const revoke = async (inv: OrgInvitation) => {
    setRevoking(inv.id);
    try {
      await organizationApi.revokeInvitation(orgId, inv.id);
      toast.success('Invitation revoked');
      await onChanged();
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Failed to revoke invitation'));
    } finally {
      setRevoking(null);
    }
  };

  return (
    <section className="space-y-3">
      <h2 className="font-display text-lg font-semibold text-foreground">Invitations</h2>
      <form onSubmit={send} className="panel grid gap-4 rounded-lg p-5 sm:grid-cols-[1fr_200px_auto] sm:items-end">
        <div className="space-y-1.5">
          <Label htmlFor="invite-email">Email</Label>
          <Input id="invite-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)}
            required maxLength={254} placeholder="teammate@example.com" />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="invite-role">Role</Label>
          <Select value={role} onValueChange={(v) => v && setRole(v as AssignableRole)}>
            <SelectTrigger id="invite-role" className="w-full">
              <SelectValue>{ROLE_LABEL[role]}</SelectValue>
            </SelectTrigger>
            <SelectContent>
              {roles.map((r) => (
                <SelectItem key={r} value={r} className="text-sm py-2">{ROLE_LABEL[r]}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <Button type="submit" disabled={sending || !email.trim()} className="gap-1.5">
          <UserPlus className="size-3.5" aria-hidden="true" /> {sending ? 'Sending…' : 'Invite'}
        </Button>
        <p className="-mt-2 text-xs text-muted-foreground sm:col-span-3">{ROLE_HINT[role]}</p>
      </form>

      {invitations.length > 0 && (
        <div className="panel divide-y divide-border overflow-hidden rounded-lg">
          {invitations.map((inv) => (
            <div key={inv.id} className="flex items-center gap-4 px-4 py-3 sm:px-5">
              <div className="min-w-0 flex-1">
                <p className="data truncate text-sm">{inv.email}</p>
                <p className="text-xs text-muted-foreground">
                  {ROLE_LABEL[inv.role]} · expires {format(new Date(inv.expires_at), 'MMM d, yyyy')}
                </p>
              </div>
              <Button variant="ghost" size="sm" onClick={() => revoke(inv)} disabled={revoking === inv.id}
                aria-label={`Revoke invitation for ${inv.email}`} className="gap-1.5 text-muted-foreground hover:text-destructive">
                <X className="size-3.5" aria-hidden="true" /> Revoke
              </Button>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
