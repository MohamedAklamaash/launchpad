import { Check, Minus } from 'lucide-react';
import { ROLE_LABEL, roleCan, type Capability } from '@/lib/org-matrix';
import type { OrgRole } from '@/types/organization';

const ROLES: OrgRole[] = ['owner', 'admin', 'developer', 'viewer'];

const ROWS: { label: string; capability: Capability | null }[] = [
  { label: 'See status and deploy results', capability: null },
  { label: 'Deploy, roll back, edit env vars, read logs', capability: 'deploy' },
  { label: 'Create infrastructure, databases and domains', capability: 'create_infrastructure' },
  { label: 'Invite, remove and change roles', capability: 'members_invite' },
  { label: 'Billing, exit and transfer ownership', capability: 'billing' },
];

export function RoleReference() {
  return (
    <details className="group panel rounded-lg">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 rounded-lg px-4 py-3 text-sm font-medium text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60 sm:px-5 [&::-webkit-details-marker]:hidden">
        What each role can do
        <span className="text-xs font-normal text-muted-foreground group-open:hidden">Show</span>
        <span className="hidden text-xs font-normal text-muted-foreground group-open:inline">Hide</span>
      </summary>
      <div className="overflow-x-auto border-t border-border">
        <table className="w-full min-w-[480px] text-left text-xs">
          <thead>
            <tr className="text-muted-foreground">
              <th scope="col" className="px-4 py-2.5 font-medium sm:px-5">Capability</th>
              {ROLES.map((r) => (
                <th key={r} scope="col" className="w-20 px-2 py-2.5 text-center font-medium">{ROLE_LABEL[r]}</th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-border border-t border-border">
            {ROWS.map((row) => (
              <tr key={row.label}>
                <th scope="row" className="px-4 py-2.5 font-normal text-foreground sm:px-5">{row.label}</th>
                {ROLES.map((r) => {
                  const yes = row.capability === null || roleCan(r, row.capability);
                  return (
                    <td key={r} className="px-2 py-2.5 text-center">
                      {yes ? (
                        <Check className="mx-auto size-3.5 text-foreground" aria-hidden="true" />
                      ) : (
                        <Minus className="mx-auto size-3.5 text-faint" aria-hidden="true" />
                      )}
                      <span className="sr-only">{yes ? 'Yes' : 'No'}</span>
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}
