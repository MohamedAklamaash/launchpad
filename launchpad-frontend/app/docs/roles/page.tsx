import type { Metadata } from 'next';
import { Check, Minus } from 'lucide-react';
import { DocsShell } from '@/components/docs/docs-shell';
import { Bullets, Section, Table } from '@/components/docs/prose';
import { Capability, ROLE_LABEL, roleCan } from '@/lib/org-matrix';
import type { OrgRole } from '@/types/organization';

export const metadata: Metadata = {
  title: 'Roles and permissions',
  description: 'What owners, admins, developers and viewers can do in a Launchpad organization.',
  alternates: { canonical: '/docs/roles' },
};

const ROLES: OrgRole[] = ['owner', 'admin', 'developer', 'viewer'];

const ROWS: { label: string; capability: Capability | 'view' }[] = [
  { label: 'See infrastructures, apps and deploys', capability: 'view' },
  { label: 'Deploy', capability: 'deploy' },
  { label: 'Roll back', capability: 'rollback' },
  { label: 'Read logs and metrics', capability: 'logs_metrics' },
  { label: 'Edit environment variables', capability: 'env_vars' },
  { label: 'Add an AWS account', capability: 'create_infrastructure' },
  { label: 'Databases', capability: 'databases' },
  { label: 'Custom domains', capability: 'custom_domains' },
  { label: 'Costs', capability: 'costs' },
  { label: 'Delete an application', capability: 'delete_application' },
  { label: 'Invite members', capability: 'members_invite' },
  { label: 'Remove members', capability: 'members_remove' },
  { label: 'Change roles', capability: 'members_change_role' },
  { label: 'Infrastructure settings, policy refresh, reprovision', capability: 'manage_infrastructure' },
  { label: 'Delete an infrastructure', capability: 'delete_infrastructure' },
  { label: 'Exit export and complete exit', capability: 'exit' },
];

function Mark({ yes, role, label }: { yes: boolean; role: string; label: string }) {
  return yes ? (
    <span className="inline-flex text-success"><Check className="size-4" aria-hidden="true" /><span className="sr-only">{role} can: {label}</span></span>
  ) : (
    <span className="inline-flex text-muted-foreground/60"><Minus className="size-4" aria-hidden="true" /><span className="sr-only">{role} cannot: {label}</span></span>
  );
}

export default function Roles() {
  return (
    <DocsShell
      current="/docs/roles"
      eyebrow="Roles and permissions"
      title="Who can do what"
      lead={<p>Every member of an organization has one of four roles. The same rules are enforced by the API, not only hidden in the dashboard.</p>}
    >
      <Table
        caption="Role permissions"
        head={['Action', ...ROLES.map((r) => ROLE_LABEL[r])]}
        rows={ROWS.map(({ label, capability }) => [
          label,
          ...ROLES.map((r) => (
            <Mark key={r} yes={capability === 'view' || roleCan(r, capability)} role={ROLE_LABEL[r]} label={label} />
          )),
        ])}
      />

      <Section id="members" title="Members and invitations">
        <Bullets>
          <li>Owners and admins invite people by email as admin, developer or viewer. Only the owner can invite, promote or remove admins.</li>
          <li>An invitation is single-use and expires after 7 days. The person signs in with the email address it was sent to.</li>
          <li>Removing a member signs them out everywhere and cancels pending invitations to their email.</li>
          <li>Any member except the owner can leave an organization. The owner transfers ownership first.</li>
        </Bullets>
      </Section>

      <Section id="ownership" title="Ownership">
        <Bullets>
          <li>Each organization has exactly one owner. The owner role can’t be assigned by changing a role; it moves only by transfer.</li>
          <li>The owner of a team organization can transfer ownership to another member. The old owner becomes an admin and signs in again.</li>
          <li>A personal organization can’t change owner.</li>
        </Bullets>
      </Section>
    </DocsShell>
  );
}
