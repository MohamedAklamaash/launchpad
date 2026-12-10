'use client';

import { useEffect, useState } from 'react';
import { ShieldAlert } from 'lucide-react';
import { organizationApi } from '@/lib/api/organizations';
import type { OrgMember, OrgRole } from '@/types/organization';

type State = { orgId: string; owner: OrgMember | null; failed: boolean };

// auth-service masks an email-like display name to this for viewers (member-view.ts).
const MASKED_NAME = 'Member';

function OwnerLine({ owner, viewer }: { owner: OrgMember; viewer: boolean }) {
  const hidden = viewer && owner.display_name === MASKED_NAME;
  return (
    <p className="mt-0.5 text-muted-foreground">
      Report security concerns about this organization (access, roles, a compromised account) to its owner
      {hidden ? null : (
        <>
          ,{' '}
          {owner.email === owner.display_name ? (
            <a href={`mailto:${owner.email}`} className="text-foreground underline-offset-4 hover:underline">{owner.email}</a>
          ) : (
            <span className="text-foreground">{owner.display_name}</span>
          )}
        </>
      )}
      {owner.email && owner.email !== owner.display_name ? (
        <>
          {' '}
          (<a href={`mailto:${owner.email}`} className="text-foreground underline-offset-4 hover:underline">{owner.email}</a>)
        </>
      ) : null}
      .
      {viewer &&
        ` As a viewer you cannot see their ${hidden ? 'name or email' : 'email'} here; ask an admin or developer in the organization.`}
    </p>
  );
}

// Security reports for an organization go to its owner. Reuses the members list, which the
// server scopes to the caller's own organization and strips emails from for viewers.
export function OrgSecurityContact({ orgId, myRole }: { orgId: string; myRole: OrgRole }) {
  const [state, setState] = useState<State | null>(null);

  useEffect(() => {
    if (myRole === 'owner') return;
    let cancelled = false;
    organizationApi
      .members(orgId)
      .then((members) => {
        if (!cancelled) setState({ orgId, owner: members.find((m) => m.role === 'owner') ?? null, failed: false });
      })
      .catch(() => {
        if (!cancelled) setState({ orgId, owner: null, failed: true });
      });
    return () => {
      cancelled = true;
    };
  }, [orgId, myRole]);

  const current = state?.orgId === orgId ? state : null;

  return (
    <div className="flex gap-3 rounded-md border border-border bg-surface-1 p-4">
      <ShieldAlert className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      <div className="min-w-0 text-sm">
        <p className="font-medium text-foreground">Security contact</p>
        {myRole === 'owner' ? (
          <p className="mt-0.5 text-muted-foreground">
            You are this organization&apos;s owner. Members report security concerns about it (access, roles, a
            compromised account) to you.
          </p>
        ) : current?.owner ? (
          <OwnerLine owner={current.owner} viewer={myRole === 'viewer'} />
        ) : (
          <p className="mt-0.5 text-muted-foreground">
            {current?.failed
              ? 'Could not load the owner. Security concerns about this organization go to its owner.'
              : 'Loading the owner…'}
          </p>
        )}
      </div>
    </div>
  );
}
