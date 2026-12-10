"use client";

import { UserPlus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { User } from "@/types/auth";
import { Member, RANK } from "../_lib/constants";
import { MemberRow } from "./member-row";

export function TeamMembersTab({
  user,
  members,
  pendingCount,
  canInvite,
  infraCount,
  openInvite,
  setRemoveTarget,
}: {
  user: User;
  members: Member[];
  pendingCount: number;
  canInvite: boolean;
  infraCount: number;
  openInvite: () => void;
  setRemoveTarget: (m: Member) => void;
}) {
  const myRank = RANK[user.role ?? "guest"] ?? 0;

  return (
    <section className="space-y-3">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-baseline gap-2.5 min-w-0">
          <h2 className="text-sm font-medium text-foreground">Organization</h2>
          <span className="truncate text-xs text-muted-foreground">
            {members.length + 1}{" "}
            {members.length === 0 ? "member" : "members"}
            {pendingCount > 0 ? ` · ${pendingCount} pending` : ""}
          </span>
        </div>
        {canInvite && (
          <Button
            size="sm"
            onClick={openInvite}
            disabled={infraCount === 0}
            className="gap-1.5 shrink-0"
          >
            <UserPlus className="size-3.5" /> Invite member
          </Button>
        )}
      </div>
      <div className="rounded-lg border border-border bg-card divide-y divide-border">
        <MemberRow
          name={user.user_name}
          email={user.email}
          role={user.role}
          profileUrl={user.profile_url}
          tag="You · Owner"
        />
        {members.map((m) => (
          <MemberRow
            key={m.id}
            name={m.user_name}
            email={m.email}
            role={m.role}
            infraRoles={m.infraRoles}
            pending={m.pending}
            onRemove={
              myRank > (RANK[m.role] ?? 0)
                ? () => setRemoveTarget(m)
                : undefined
            }
          />
        ))}
        {members.length === 0 && (
          <div className="px-5 py-8 text-center">
            <p className="text-sm font-medium text-foreground">
              No teammates yet
            </p>
            <p className="text-xs text-muted-foreground mt-1 mb-4 max-w-xs mx-auto">
              {canInvite
                ? "Invite people into any of your infrastructures with a role scoped to that infrastructure."
                : "Only the owner can invite members."}
            </p>
            {canInvite && (
              <Button
                size="sm"
                variant="outline"
                onClick={openInvite}
                disabled={infraCount === 0}
                className="gap-1.5"
              >
                <UserPlus className="size-3.5" /> Invite member
              </Button>
            )}
          </div>
        )}
      </div>
      <p className="px-1 text-xs text-muted-foreground">
        <span className="inline-block w-1.5 h-1.5 rounded-full bg-warning align-middle mr-1.5" />
        Pending means the invite hasn&apos;t been accepted (email
        not verified) yet.
      </p>
    </section>
  );
}
