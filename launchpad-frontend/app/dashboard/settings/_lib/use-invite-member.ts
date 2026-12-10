import { useState } from "react";
import { toast } from "sonner";
import { authApi } from "@/lib/api/auth";
import { Infrastructure } from "@/types/infrastructure";
import { InvitedUser } from "@/types/auth";
import { emptyInvite } from "./constants";

export function useInviteMember(
  infras: Infrastructure[],
  setInvited: (users: InvitedUser[]) => void,
) {
  const [inviteOpen, setInviteOpen] = useState(false);
  const [inviteForm, setInviteForm] = useState(emptyInvite);
  const [inviting, setInviting] = useState(false);
  const [inviteUrl, setInviteUrl] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const inviteInfra = infras.find((i) => i.id === inviteForm.infra_id);

  const openInvite = () => {
    setInviteUrl(null);
    setInviteForm({ ...emptyInvite, infra_id: infras[0]?.id ?? "" });
    setInviteOpen(true);
  };

  const handleInvite = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!inviteForm.infra_id) return;
    setInviting(true);
    try {
      await authApi.inviteUser(inviteForm);
      setInviteUrl(
        `${window.location.origin}/login?email=${encodeURIComponent(inviteForm.email)}`,
      );
      toast.success(
        `Invited ${inviteForm.user_name} to ${inviteInfra?.name ?? "the infrastructure"}`,
      );
      setInvited(await authApi.listInvitedUsers());
    } catch (err: unknown) {
      const e = err as {
        response?: { data?: { message?: string; error?: string } };
      };
      toast.error(
        e.response?.data?.message ||
          e.response?.data?.error ||
          "Failed to invite",
      );
    } finally {
      setInviting(false);
    }
  };

  const inviteElsewhere = () => {
    setInviteUrl(null);
    setInviteForm((f) => ({
      ...f,
      infra_id: infras.find((i) => i.id !== f.infra_id)?.id ?? f.infra_id,
      role: "user",
    }));
  };

  const copyInviteUrl = async () => {
    if (!inviteUrl) return;
    try {
      await navigator.clipboard.writeText(inviteUrl);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      toast.error("Couldn't copy. Select the link and copy it by hand.");
    }
  };

  return {
    inviteOpen,
    setInviteOpen,
    inviteForm,
    setInviteForm,
    inviting,
    inviteUrl,
    copied,
    inviteInfra,
    openInvite,
    handleInvite,
    inviteElsewhere,
    copyInviteUrl,
  };
}

export type InviteMember = ReturnType<typeof useInviteMember>;
