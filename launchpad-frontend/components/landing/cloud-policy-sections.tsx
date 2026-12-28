import { ProviderMark, StatusChip } from '@/components/provider-mark';
import { computeLabel } from '@/lib/cloud-providers';
import { adapterFor, PROVIDER_ADAPTERS } from '@/lib/providers';
import { AZURE_POLICY, BYO_POLICY, GCP_POLICY } from '@/lib/cloud-policy-summary';
import { LINKS } from '@/lib/landing-content';

type Grant = { name: string; why: string; computeTypes: readonly string[] };

function GrantList({ label, grants }: { label: string; grants: Grant[] }) {
  return (
    <div>
      <h4 className="text-xs font-medium text-muted-foreground">{label}</h4>
      <ul className="mt-2 divide-y divide-border rounded-lg border border-border">
        {grants.map((g) => (
          <li key={g.name} className="px-4 py-2.5">
            <p className="flex flex-wrap items-center gap-2">
              <code className="break-all font-mono text-xs text-foreground">{g.name}</code>
              {g.computeTypes.map((c) => (
                <span key={c} className="rounded-sm bg-surface-3 px-1.5 py-px text-[0.6875rem] text-muted-foreground">
                  {computeLabel(c)} only
                </span>
              ))}
            </p>
            <p className="mt-0.5 text-sm text-muted-foreground">{g.why}</p>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Cannot({ items }: { items: readonly string[] }) {
  return (
    <div>
      <h4 className="text-xs font-medium text-muted-foreground">What it cannot do</h4>
      <ul className="mt-2 list-disc space-y-1.5 pl-5 text-sm text-muted-foreground">
        {items.map((t) => <li key={t}>{t}</li>)}
      </ul>
    </div>
  );
}

const h3 = 'flex items-center gap-2 text-lg font-semibold text-foreground';
const gcp = adapterFor('gcp');
const azure = adapterFor('azure');
const byo = adapterFor('byo');
const OTHER_LABELS = new Intl.ListFormat('en', { type: 'conjunction' }).format(
  PROVIDER_ADAPTERS.filter((a) => a.id !== 'aws').map((a) => a.label),
);
const doc = (file: string) => `${LINKS.repo}/blob/main/docs/${file}`;

export function CloudPolicySections() {
  return (
    <section aria-labelledby="other-clouds">
      <h2 id="other-clouds" className="text-xl font-semibold text-foreground sm:text-2xl">{OTHER_LABELS}</h2>
      <p className="mt-3 max-w-3xl text-sm text-muted-foreground">
        Google Cloud and Azure are in Beta: live and real-capable, not yet verified on a real account. Their scripts are tested with
        stubbed gcloud and az command-line tools and their provisioning is mock-verified; neither has run against a real project or
        subscription yet, and outside demo deployments each connects only when the operator turns its real path on. Launchpad stores no credential for Google Cloud and one sealed, one-year client secret for Azure. Your own Kubernetes
        cluster is GA: agent mode has run end to end on a real cluster, and direct mode is proven in CI against a real kind cluster.
        In direct mode Launchpad stores your cluster&rsquo;s ServiceAccount token sealed with AES-256-GCM; in agent mode it stores no
        cluster token. Connecting a real cluster is enabled per deployment. The lists below are generated from the same policy
        data the scripts apply.
      </p>
      <div className="mt-8 grid gap-10 lg:grid-cols-2">
        <article aria-labelledby="gcp-grants" className="min-w-0 space-y-5">
          <h3 id="gcp-grants" className={h3}>
            <ProviderMark provider={gcp.id} size={22} /> {gcp.label} <StatusChip status={gcp.status} />
          </h3>
          <p className="text-sm text-muted-foreground">
            The script creates a Launchpad service account in your project and grants it these roles there (policy v{GCP_POLICY.version}). Launchpad reaches it keylessly, through a workload identity provider that trusts only this infrastructure&rsquo;s tokens; no key exists. Most roles are project-wide predefined roles, not limited to resources Launchpad creates. On a Compute Engine (Docker host) infrastructure the VM grant is a custom role with an IAM condition, so it reaches only VMs, disks and firewall rules named lp-*.
            Your apps and your image builds run as separate service accounts, <code className="font-mono text-xs">{GCP_POLICY.actAsOnlyOn}</code>, and those are
            the only ones Launchpad can act as.
          </p>
          <GrantList label="Roles on your project" grants={GCP_POLICY.deployerRoles.map((r) => ({ name: r.role, why: r.why, computeTypes: r.computeTypes }))} />
          <GrantList label="Roles your apps run with" grants={GCP_POLICY.runtimeRoles.map((r) => ({ name: r.role, why: r.why, computeTypes: r.computeTypes }))} />
          <GrantList label="APIs the script enables" grants={GCP_POLICY.apis.map((a) => ({ name: a.api, why: a.why, computeTypes: [] }))} />
          <Cannot items={GCP_POLICY.cannot} />
          <a href={doc('ONBOARDING_GCP.md')} target="_blank" rel="noopener noreferrer" className="inline-block text-sm font-medium text-brand underline-offset-4 hover:underline">
            Connecting {gcp.label}
          </a>
        </article>
        <article aria-labelledby="azure-grants" className="min-w-0 space-y-5">
          <h3 id="azure-grants" className={h3}>
            <ProviderMark provider={azure.id} size={22} /> {azure.label} <StatusChip status={azure.status} />
          </h3>
          <p className="text-sm text-muted-foreground">
            The script creates a Launchpad service principal with a custom role scoped to {AZURE_POLICY.scope} in your subscription
            (policy v{AZURE_POLICY.version}). These are every action that role allows.
          </p>
          <GrantList label="Custom role actions" grants={AZURE_POLICY.actions.map((a) => ({ name: a.action, why: a.why, computeTypes: a.computeTypes }))} />
          <Cannot items={AZURE_POLICY.cannot} />
          <a href={doc('ONBOARDING_AZURE.md')} target="_blank" rel="noopener noreferrer" className="inline-block text-sm font-medium text-brand underline-offset-4 hover:underline">
            Connecting {azure.label}
          </a>
        </article>
        <article aria-labelledby="byo-grants" className="min-w-0 space-y-5">
          <h3 id="byo-grants" className={h3}>
            <ProviderMark provider={byo.id} size={22} /> {byo.label} <StatusChip status={byo.status} />
          </h3>
          <p className="text-sm text-muted-foreground">
            The script creates one namespace and a <code className="font-mono text-xs">{BYO_POLICY.serviceAccount}</code> ServiceAccount
            with a Role that covers that namespace only (policy v{BYO_POLICY.version}). No API access to Secrets; the namespace must be
            new, because a Deployment can mount any Secret in its own namespace. The only ClusterRole is optional and read only: with
            <code className="font-mono text-xs"> --discovery</code> the script binds <code className="font-mono text-xs">{BYO_POLICY.clusterRole}</code> so
            the dashboard can list what already runs in the rest of the cluster.
          </p>
          <GrantList
            label="Role rules in your namespace"
            grants={BYO_POLICY.rules.map((r) => ({
              name: `${r.verbs.join(', ')} ${r.resources.map((res) => (r.group === 'core' ? res : `${res}.${r.group}`)).join(', ')}${r.names.length ? ` (only ${r.names.join(', ')})` : ''}`,
              why: r.why,
              computeTypes: [],
            }))}
          />
          <GrantList
            label="Optional cluster-wide read access (--discovery)"
            grants={BYO_POLICY.discoveryRules.map((r) => ({
              name: `${r.verbs.join(', ')} ${r.resources.map((res) => (r.group === 'core' ? res : `${res}.${r.group}`)).join(', ')}`,
              why: r.why,
              computeTypes: [],
            }))}
          />
          <Cannot items={BYO_POLICY.cannot} />
          <a href={doc('ONBOARDING_KUBERNETES.md')} target="_blank" rel="noopener noreferrer" className="inline-block text-sm font-medium text-brand underline-offset-4 hover:underline">
            Connecting your Kubernetes cluster
          </a>
        </article>
      </div>
    </section>
  );
}
