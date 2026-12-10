'use client';

import { format } from 'date-fns';
import { Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { ROLE_LABEL } from '@/lib/org-matrix';
import type { AssignableRole, OrgMember } from '@/types/organization';

export function RoleBadge({ role }: { role: OrgMember['role'] }) {
  return (
    <span className="text-xs px-1.5 py-0.5 rounded-md border border-border bg-surface-1 text-muted-foreground">
      {ROLE_LABEL[role]}
    </span>
  );
}

export function MemberRow({
  member,
  self,
  canManage,
  roles,
  onChangeRole,
  onRemove,
}: {
  member: OrgMember;
  self: boolean;
  canManage: boolean;
  roles: readonly AssignableRole[];
  onChangeRole: (role: AssignableRole) => Promise<void>;
  onRemove: () => void;
}) {
  const isOwner = member.role === 'owner';
  const editable = canManage && !isOwner && !!member.account_id;
  return (
    <div className="flex items-center gap-4 px-5 py-3.5">
      <div className="min-w-0 flex-1">
        <p className="flex min-w-0 items-baseline text-sm font-medium text-foreground">
          <span className="truncate">{member.display_name}</span>
          {self && <span className="ml-2 shrink-0 font-mono text-xs text-brand">You</span>}
        </p>
        {member.email && <p className="text-xs text-muted-foreground truncate">{member.email}</p>}
      </div>
      <span className="hidden sm:block text-xs text-muted-foreground font-mono">
        {format(new Date(member.joined_at), 'MMM d, yyyy')}
      </span>
      {editable ? (
        <Select value={member.role} onValueChange={(v) => v && v !== member.role && void onChangeRole(v as AssignableRole)}>
          <SelectTrigger size="sm" aria-label={`Role for ${member.display_name}`} className="w-32">
            <SelectValue>{ROLE_LABEL[member.role]}</SelectValue>
          </SelectTrigger>
          <SelectContent>
            {roles.map((r) => (
              <SelectItem key={r} value={r} className="text-sm py-2">{ROLE_LABEL[r]}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      ) : (
        <span className="w-32 flex justify-start"><RoleBadge role={member.role} /></span>
      )}
      {canManage && !isOwner && !self && member.account_id ? (
        <Button variant="ghost" size="icon-sm" onClick={onRemove} aria-label={`Remove ${member.display_name}`}
          className="text-muted-foreground hover:text-destructive">
          <Trash2 className="size-3.5" />
        </Button>
      ) : (
        <span className="w-7" aria-hidden />
      )}
    </div>
  );
}
