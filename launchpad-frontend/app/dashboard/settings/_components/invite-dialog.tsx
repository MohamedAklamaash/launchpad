"use client";

import { Check, Copy, UserPlus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Infrastructure } from "@/types/infrastructure";
import { InviteRole, ROLE_HINTS, ROLE_STYLES } from "../_lib/constants";
import { InviteMember } from "../_lib/use-invite-member";

export function InviteDialog({
  infras,
  invite,
}: {
  infras: Infrastructure[];
  invite: InviteMember;
}) {
  const {
    inviteOpen,
    setInviteOpen,
    inviteForm,
    setInviteForm,
    inviting,
    inviteUrl,
    copied,
    inviteInfra,
    handleInvite,
    inviteElsewhere,
    copyInviteUrl,
  } = invite;

  return (
    <Dialog open={inviteOpen} onOpenChange={setInviteOpen}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="text-base font-semibold">
            {inviteUrl ? "Invitation ready" : "Invite member"}
          </DialogTitle>
        </DialogHeader>
        {inviteUrl ? (
          <div className="space-y-4">
            <p className="text-xs text-muted-foreground">
              <span className="text-foreground font-medium">
                {inviteForm.user_name}
              </span>{" "}
              was invited to{" "}
              <span className="text-foreground font-medium">
                {inviteInfra?.name}
              </span>{" "}
              as{" "}
              <span
                className={`font-medium ${ROLE_STYLES[inviteForm.role]?.split(" ").pop()}`}
              >
                {inviteForm.role}
              </span>
              . Share this sign-in link and the temporary password you set.
            </p>
            <div className="rounded-lg border border-border bg-surface-1 p-3 flex items-center gap-3">
              <p className="flex-1 text-xs font-mono text-muted-foreground break-all">
                {inviteUrl}
              </p>
              <button
                onClick={copyInviteUrl}
                className="shrink-0 rounded-sm text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60"
                aria-label="Copy link"
              >
                {copied ? (
                  <Check className="size-4 text-success" />
                ) : (
                  <Copy className="size-4" />
                )}
              </button>
            </div>
            <div className="flex gap-2">
              {infras.length > 1 && (
                <Button
                  variant="outline"
                  onClick={inviteElsewhere}
                  className="flex-1 gap-1.5"
                >
                  <UserPlus className="size-3.5" /> Add to another
                </Button>
              )}
              <Button onClick={() => setInviteOpen(false)} className="flex-1">
                Done
              </Button>
            </div>
          </div>
        ) : (
          <form onSubmit={handleInvite} className="space-y-4">
            <div className="space-y-1.5">
              <Label htmlFor="inv-infra">Infrastructure</Label>
              <Select
                value={inviteForm.infra_id}
                onValueChange={(v) => {
                  if (v) setInviteForm({ ...inviteForm, infra_id: v });
                }}
              >
                <SelectTrigger id="inv-infra" className="w-full">
                  <SelectValue placeholder="Select an infrastructure">
                    {inviteInfra?.name}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent>
                  {infras.map((i) => (
                    <SelectItem
                      key={i.id}
                      value={i.id}
                    >
                      {i.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label htmlFor="inv-email">Email</Label>
                <Input
                  id="inv-email"
                  type="email"
                  placeholder="user@example.com"
                  value={inviteForm.email}
                  onChange={(e) =>
                    setInviteForm({ ...inviteForm, email: e.target.value })
                  }
                  required
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="inv-user">Username</Label>
                <Input
                  id="inv-user"
                  type="text"
                  placeholder="johndoe"
                  value={inviteForm.user_name}
                  onChange={(e) =>
                    setInviteForm({
                      ...inviteForm,
                      user_name: e.target.value,
                    })
                  }
                  required
                />
              </div>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="inv-pass">Temporary password</Label>
              <Input
                id="inv-pass"
                type="password"
                placeholder="At least 6 characters"
                value={inviteForm.password}
                onChange={(e) =>
                  setInviteForm({ ...inviteForm, password: e.target.value })
                }
                required
                minLength={6}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="inv-role">Role in this infrastructure</Label>
              <Select
                value={inviteForm.role}
                onValueChange={(v) =>
                  setInviteForm({ ...inviteForm, role: v as InviteRole })
                }
              >
                <SelectTrigger id="inv-role" className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {ROLE_HINTS.map((r) => (
                    <SelectItem
                      key={r.value}
                      value={r.value}
                    >
                      <span className="font-medium">{r.label}</span>
                      <span className="text-muted-foreground">
                        {" "}
                        : {r.hint}
                      </span>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <Button
              type="submit"
              disabled={inviting || !inviteForm.infra_id}
              className="w-full mt-1"
            >
              {inviting ? "Sending…" : "Send invite"}
            </Button>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}
