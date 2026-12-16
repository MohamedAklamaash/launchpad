"use client";

import { Users } from "lucide-react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { OrgSecurityContact } from "@/components/org-security-contact";
import { OrgTtlDefault } from "./org-ttl-default";
import { ROLE_LABEL } from "@/lib/org-matrix";
import { useOrgRole } from "@/lib/use-org-role";

export function OrganizationTab({
  orgRole,
}: {
  orgRole: ReturnType<typeof useOrgRole>;
}) {
  return (
    <section className="space-y-3">
      <h2 className="font-display text-lg font-semibold text-foreground">Organization</h2>
      <div className="panel space-y-4 rounded-lg p-5">
        {orgRole.org ? (
          <>
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="truncate text-base font-medium text-foreground">
                  {orgRole.org.name}
                </p>
                <p className="text-xs text-muted-foreground mt-0.5">
                  {orgRole.org.is_personal ? "Personal" : "Team"}{" "}
                  organization
                </p>
              </div>
              <span className="inline-flex shrink-0 items-center rounded-sm border border-border bg-surface-1 px-1.5 py-0.5 text-2xs font-medium text-foreground">
                {ROLE_LABEL[orgRole.org.role]}
              </span>
            </div>
            <Link
              href={`/dashboard/organizations/${orgRole.org.id}/members`}
              className="inline-flex"
            >
              <Button variant="outline" size="sm" className="gap-1.5">
                <Users className="size-3.5" aria-hidden="true" /> Manage members and name
              </Button>
            </Link>
            <OrgTtlDefault myRole={orgRole.org.role} />
            <OrgSecurityContact
              orgId={orgRole.org.id}
              myRole={orgRole.org.role}
            />
          </>
        ) : (
          <p className="text-sm text-muted-foreground">
            {orgRole.loading
              ? "Loading organization…"
              : "No active organization. Pick one from the switcher in the header."}
          </p>
        )}
      </div>
    </section>
  );
}
