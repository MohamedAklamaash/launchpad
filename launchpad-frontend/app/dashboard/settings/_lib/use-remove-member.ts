import { useState } from "react";
import { toast } from "sonner";
import { infrastructureApi } from "@/lib/api/infrastructures";
import { authApi } from "@/lib/api/auth";
import { Infrastructure } from "@/types/infrastructure";
import { InvitedUser } from "@/types/auth";
import { Member } from "./constants";

export function useRemoveMember(
  infras: Infrastructure[],
  setInvited: (users: InvitedUser[]) => void,
) {
  const [removeTarget, setRemoveTarget] = useState<Member | null>(null);
  const [removing, setRemoving] = useState(false);

  const doRemove = async () => {
    if (!removeTarget) return;
    setRemoving(true);
    try {
      const owned = new Set(infras.map((i) => i.id));
      const scopedInfraIds = removeTarget.infraIds.filter((id) =>
        owned.has(id),
      );
      if (scopedInfraIds.length === 0) {
        toast.error(
          "You don't manage any organization this member belongs to.",
        );
        return;
      }
      const results = await Promise.allSettled(
        scopedInfraIds.map((id) =>
          infrastructureApi.removeUser(id, removeTarget.id).then(() => id),
        ),
      );
      const removed = results.flatMap((r) =>
        r.status === "fulfilled" ? [r.value] : [],
      );
      if (removed.length > 0) {
        await authApi.removeMemberFromOrg(removeTarget.id, removed);
      }
      const failed = scopedInfraIds.length - removed.length;
      if (failed > 0) {
        toast.error(
          `Removed from ${removed.length} of ${scopedInfraIds.length} infrastructures. Reopen to retry the rest.`,
        );
      } else {
        toast.success(
          `${removeTarget.user_name} removed from the organization`,
        );
      }
      setInvited(await authApi.listInvitedUsers());
      setRemoveTarget(null);
    } catch (e: unknown) {
      const err = e as {
        response?: { data?: { message?: string; error?: string } };
      };
      toast.error(
        err.response?.data?.message ||
          err.response?.data?.error ||
          "Failed to remove member",
      );
    } finally {
      setRemoving(false);
    }
  };

  return { removeTarget, setRemoveTarget, removing, doRemove };
}
