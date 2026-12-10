"use client";

import { Github, Rocket, Server, User as UserIcon, Users } from "lucide-react";
import Image from "next/image";
import { ORGS_ENABLED } from "@/lib/orgs-enabled";
import { ROLE_LABEL } from "@/lib/org-matrix";
import { useOrgRole } from "@/lib/use-org-role";
import { User } from "@/types/auth";
import { ROLE_STYLES, roleLabel } from "../_lib/constants";
import { Row } from "./row";
import { Stat } from "./stat";

export function ProfileTab({
  user,
  orgRole,
  canSeeOrg,
  infraCount,
  appCount,
  memberCount,
}: {
  user: User;
  orgRole: ReturnType<typeof useOrgRole>;
  canSeeOrg: boolean;
  infraCount: number;
  appCount: number | null;
  memberCount: number;
}) {
  return (
    <section className="space-y-3">
      <h2 className="text-sm font-medium text-foreground">Profile</h2>
      <div className="rounded-lg border border-border bg-card p-5">
        <div className="flex items-center gap-4">
          <span className="flex size-14 shrink-0 items-center justify-center overflow-hidden rounded-full border border-border bg-surface-2">
            {user.profile_url ? (
              <Image
                src={user.profile_url}
                alt=""
                width={56}
                height={56}
                className="w-14 h-14 object-cover"
              />
            ) : (
              <UserIcon className="w-6 h-6 text-muted-foreground" />
            )}
          </span>
          <div className="min-w-0">
            <p className="text-base font-medium text-foreground truncate">
              {user.user_name}
            </p>
            <p className="text-sm text-muted-foreground truncate">
              {user.email}
            </p>
          </div>
          {ORGS_ENABLED ? (
            orgRole.org && (
              <span className="ml-auto shrink-0 text-xs px-2 py-0.5 rounded-md border border-border bg-surface-1 text-muted-foreground">
                {ROLE_LABEL[orgRole.org.role]}
              </span>
            )
          ) : (
            <span
              className={`ml-auto shrink-0 text-xs px-2 py-0.5 rounded-md border ${ROLE_STYLES[user.role] ?? ROLE_STYLES.guest}`}
            >
              {roleLabel(user.role)}
            </span>
          )}
        </div>

        <div className={`mt-5 grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-border bg-border ${canSeeOrg && !ORGS_ENABLED ? "sm:grid-cols-3" : ""}`}>
          <Stat
            icon={Server}
            tint="text-muted-foreground"
            label="Infrastructures"
            value={infraCount}
          />
          <Stat
            icon={Rocket}
            tint="text-muted-foreground"
            label="Applications"
            value={appCount}
          />
          {canSeeOrg && !ORGS_ENABLED && (
            <Stat
              icon={Users}
              tint="text-muted-foreground"
              label="Members"
              value={memberCount}
            />
          )}
        </div>

        <div className="mt-4 rounded-lg border border-border bg-surface-1 divide-y divide-border">
          {user.metadata?.github?.username && (
            <Row label="GitHub">
              <span className="flex items-center gap-1.5 text-foreground/80">
                <Github className="size-3.5" />
                {user.metadata.github.username}
              </span>
            </Row>
          )}
          <Row label="Member since">
            <span className="text-foreground/80">
              {new Date(user.created_at).toLocaleDateString(
                undefined,
                { year: "numeric", month: "long", day: "numeric" },
              )}
            </span>
          </Row>
        </div>
      </div>
    </section>
  );
}
