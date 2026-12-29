"use client";

import { Github, Rocket, Server, User as UserIcon, Users } from "lucide-react";
import Image from "next/image";
import dynamic from "next/dynamic";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { ORGS_ENABLED } from "@/lib/orgs-enabled";
import { ROLE_LABEL } from "@/lib/org-matrix";
import { useOrgRole } from "@/lib/use-org-role";
import { User } from "@/types/auth";
import { CHIP, ROLE_STYLES, roleLabel } from "../_lib/constants";
import { NO_PASSWORD_MESSAGE } from "../_lib/password-copy";
import { Row } from "./row";
import { Stat } from "./stat";
const ChangePassword = dynamic(
  () => import("./change-password").then((m) => m.ChangePassword),
  { ssr: false },
);
const ApiTokens = dynamic(
  () => import("./api-tokens").then((m) => m.ApiTokens),
  { ssr: false },
);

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
  const [changing, setChanging] = useState(false);
  const [managingTokens, setManagingTokens] = useState(false);
  return (
    <div className="space-y-8">
    <section className="space-y-3">
      <h2 className="font-display text-lg font-semibold text-foreground">Profile</h2>
      <div className="panel rounded-lg p-5">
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
              <UserIcon className="size-6 text-muted-foreground" aria-hidden="true" />
            )}
          </span>
          <div className="min-w-0">
            <p className="text-base font-medium text-foreground truncate">
              {user.user_name}
            </p>
            <p className="data truncate text-muted-foreground">
              {user.email}
            </p>
          </div>
          {ORGS_ENABLED ? (
            orgRole.org && (
              <span className={`ml-auto ${CHIP} shrink-0 border-border bg-surface-1 text-foreground`}>
                {ROLE_LABEL[orgRole.org.role]}
              </span>
            )
          ) : (
            <span
              className={`ml-auto shrink-0 ${CHIP} ${ROLE_STYLES[user.role] ?? ROLE_STYLES.guest}`}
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

        <div className="panel-inset mt-4 divide-y divide-border rounded-lg">
          {user.metadata?.github?.username && (
            <Row label="GitHub">
              <span className="data flex items-center gap-1.5">
                <Github className="size-3.5" />
                {user.metadata.github.username}
              </span>
            </Row>
          )}
          <Row label="Member since">
            <span>
              {new Date(user.created_at).toLocaleDateString(
                undefined,
                { year: "numeric", month: "long", day: "numeric" },
              )}
            </span>
          </Row>
        </div>
      </div>
    </section>
    {user.metadata?.github ? (
      <section className="space-y-3" aria-labelledby="password-heading">
        <h2 id="password-heading" className="font-display text-lg font-semibold text-foreground">Password</h2>
        <p className="panel rounded-lg p-5 text-sm text-muted-foreground">{NO_PASSWORD_MESSAGE}</p>
      </section>
    ) : changing ? (
      <ChangePassword user={user} />
    ) : (
      <section className="space-y-3" aria-labelledby="password-heading">
        <h2 id="password-heading" className="font-display text-lg font-semibold text-foreground">Password</h2>
        <div className="panel flex items-center justify-between gap-4 rounded-lg p-5">
          <p className="text-sm text-muted-foreground">Change the password you use to sign in with email.</p>
          <Button type="button" variant="outline" onClick={() => setChanging(true)}>Change password</Button>
        </div>
      </section>
    )}
    {managingTokens ? (
      <ApiTokens />
    ) : (
      <section className="space-y-3" aria-labelledby="api-tokens-heading">
        <h2 id="api-tokens-heading" className="font-display text-lg font-semibold text-foreground">API tokens</h2>
        <div className="panel flex items-center justify-between gap-4 rounded-lg p-5">
          <p className="text-sm text-muted-foreground">Create tokens for the launchpad CLI and the MCP server.</p>
          <Button type="button" variant="outline" onClick={() => setManagingTokens(true)}>Manage API tokens</Button>
        </div>
      </section>
    )}
    </div>
  );
}
