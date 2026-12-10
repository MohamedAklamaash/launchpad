"use client";

import { useEffect, useMemo, useState } from "react";
import { Users, CreditCard, User as UserIcon } from "lucide-react";
import { ORGS_ENABLED } from "@/lib/orgs-enabled";
import { useOrgRole } from "@/lib/use-org-role";
import { useAuthStore } from "@/lib/store/auth";
import { infrastructureApi } from "@/lib/api/infrastructures";
import { applicationApi } from "@/lib/api/applications";
import { authApi } from "@/lib/api/auth";
import { Infrastructure } from "@/types/infrastructure";
import { InvitedUser } from "@/types/auth";
import { PageHeader } from "@/components/layout/page-header";
import { cn } from "@/lib/utils";
import { toast } from "sonner";
import { Member, TabKey } from "./_lib/constants";
import { useInviteMember } from "./_lib/use-invite-member";
import { useRemoveMember } from "./_lib/use-remove-member";
import { BillingTab } from "./_components/billing-tab";
import { InviteDialog } from "./_components/invite-dialog";
import { OrganizationTab } from "./_components/organization-tab";
import { ProfileTab } from "./_components/profile-tab";
import { RemoveMemberDialog } from "./_components/remove-member-dialog";
import { TeamMembersTab } from "./_components/team-members-tab";

export default function SettingsPage() {
  const user = useAuthStore((s) => s.user);
  const orgRole = useOrgRole();
  const [infras, setInfras] = useState<Infrastructure[]>([]);
  const [invited, setInvited] = useState<InvitedUser[]>([]);
  const [appCount, setAppCount] = useState<number | null>(null);
  const [tab, setTab] = useState<TabKey>("profile");
  const invite = useInviteMember(infras, setInvited);
  const remove = useRemoveMember(infras, setInvited);
  const canSeeOrg = user?.role === "super_admin" || user?.role === "admin";
  const canInvite = user?.role === "super_admin";

  useEffect(() => {
    infrastructureApi
      .list()
      .then(async (list) => {
        setInfras(list);
        const appLists = await Promise.all(
          list.map((i) => applicationApi.list(i.id).catch(() => [])),
        );
        setAppCount(appLists.reduce((n, a) => n + a.length, 0));
      })
      .catch(() => setAppCount(0));
    if (canSeeOrg && !ORGS_ENABLED) {
      authApi
        .listInvitedUsers()
        .then(setInvited)
        .catch(() =>
          toast.error("Failed to load members", { id: "settings-members" }),
        );
    }
  }, [canSeeOrg]);

  const members = useMemo(() => {
    const infraName = new Map(infras.map((i) => [i.id, i.name]));
    return invited
      .filter((u) => u.id !== user?.id)
      .map<Member>((u) => ({
        id: u.id,
        email: u.email,
        user_name: u.user_name,
        role: u.role,
        pending: u.is_authenticated === false,
        infraIds: u.infra_id ?? [],
        infraRoles: (u.infra_id ?? []).map((id) => ({
          id,
          name: infraName.get(id) ?? id.slice(0, 8),
          role: u.roles?.[id] ?? u.role,
        })),
      }));
  }, [invited, infras, user?.id]);

  const pendingCount = members.filter((m) => m.pending).length;

  if (!user) return null;

  const tabs: {
    key: TabKey;
    label: string;
    icon: typeof UserIcon;
    show: boolean;
  }[] = [
    { key: "profile", label: "Profile", icon: UserIcon, show: true },
    {
      key: "organization",
      label: "Organization",
      icon: Users,
      show: ORGS_ENABLED || canSeeOrg,
    },
    {
      key: "billing",
      label: "Billing",
      icon: CreditCard,
      show: orgRole.allow("billing", true),
    },
  ];

  return (
    <div>
      <PageHeader title="Settings" description="Your profile, organization and account." />

      <div className="flex flex-col gap-6 md:flex-row md:gap-10">
        <nav aria-label="Settings sections" className="-mx-1 flex shrink-0 gap-1 overflow-x-auto px-1 pb-1 md:mx-0 md:w-48 md:flex-col md:overflow-visible md:p-0">
          {tabs
            .filter((t) => t.show)
            .map(({ key, label, icon: Icon }) => (
              <button
                key={key}
                onClick={() => setTab(key)}
                aria-current={tab === key ? "page" : undefined}
                className={cn(
                  "relative flex h-8 items-center gap-2.5 whitespace-nowrap rounded-md px-2.5 text-left text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60",
                  tab === key
                    ? "bg-surface-3 font-medium text-foreground"
                    : "text-muted-foreground hover:bg-surface-1 hover:text-foreground",
                )}
              >
                <Icon className="size-4" aria-hidden="true" />
                {label}
                {key === "organization" && pendingCount > 0 && (
                  <span className="ml-auto rounded-sm border border-warning/30 bg-warning-soft px-1.5 py-0.5 text-2xs font-medium tabular-nums text-foreground">
                    {pendingCount}
                  </span>
                )}
              </button>
            ))}
        </nav>

        <div className="min-w-0 max-w-2xl flex-1">
          <div key={tab} className="reveal">
            {tab === "profile" && (
              <ProfileTab
                user={user}
                orgRole={orgRole}
                canSeeOrg={canSeeOrg}
                infraCount={infras.length}
                appCount={appCount}
                memberCount={members.length + 1}
              />
            )}

            {tab === "organization" && ORGS_ENABLED && (
              <OrganizationTab orgRole={orgRole} />
            )}

            {tab === "organization" && canSeeOrg && !ORGS_ENABLED && (
              <TeamMembersTab
                user={user}
                members={members}
                pendingCount={pendingCount}
                canInvite={canInvite}
                infraCount={infras.length}
                openInvite={invite.openInvite}
                setRemoveTarget={remove.setRemoveTarget}
              />
            )}

            {tab === "billing" && <BillingTab />}
          </div>
        </div>
      </div>

      <RemoveMemberDialog
        removeTarget={remove.removeTarget}
        setRemoveTarget={remove.setRemoveTarget}
        removing={remove.removing}
        doRemove={remove.doRemove}
      />

      <InviteDialog infras={infras} invite={invite} />
    </div>
  );
}
