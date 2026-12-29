import { InfraMeta } from '@/components/infra-meta';
import type { MachineSizeSpec } from '@/lib/providers/types';
import type { AppKind } from '@/types/application';
import type { Infrastructure } from '@/types/infrastructure';
import type { NewApplicationForm } from '../_lib/types';

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[5.5rem_minmax(0,1fr)] items-baseline gap-3 py-2">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="min-w-0 text-sm text-foreground">{children}</dd>
    </div>
  );
}

function Unset() {
  return <span className="text-faint">Not set</span>;
}

export function WizardSummary({ form, kind = 'web', infra, envCount, machineSize }: { form: NewApplicationForm; kind?: AppKind; infra?: Infrastructure; envCount: number; machineSize?: MachineSizeSpec }) {
  const repo = form.project_remote_url.trim().replace(/^https:\/\/github\.com\//i, '');
  return (
    <aside aria-label="Summary" className="sticky top-6 space-y-4">
      <div className="rounded-lg border border-border bg-card shadow-card">
        <h2 className="border-b border-border px-4 py-2.5 text-sm font-medium text-foreground">Summary</h2>
        <dl className="divide-y divide-border px-4">
          <Row label="Runs on">
            {infra ? (
              <>
                <span className="block truncate">{infra.name}</span>
                <InfraMeta infra={infra} className="mt-0.5" />
              </>
            ) : (
              <Unset />
            )}
          </Row>
          <Row label="Name">{form.name ? <span className="data block truncate">{form.name}</span> : <Unset />}</Row>
          <Row label="Repository">
            {repo ? <span className="data block truncate">{repo}</span> : <Unset />}
            <span className="data block truncate text-muted-foreground">{form.project_branch || 'main'}</span>
          </Row>
          {machineSize && (
            <Row label="Machine">
              <span className="data">{machineSize.id}</span>
              <span className="data block text-muted-foreground">{machineSize.vcpu} vCPU · {machineSize.memoryGb} GB</span>
            </Row>
          )}
          {kind === 'web' ? (
            <Row label="Port">
              <span className="data">{Number.isNaN(form.port) ? '–' : form.port}</span>
            </Row>
          ) : (
            <Row label="Kind">{kind === 'cron' ? 'Cron job' : 'Background worker'}</Row>
          )}
          <Row label="Variables">
            <span className="data tabular">{envCount}</span>
          </Row>
        </dl>
      </div>
      <div className="dot-grid rounded-lg border border-dashed border-border px-4 py-3.5 text-xs leading-relaxed text-muted-foreground">
        <p className="font-medium text-foreground">What happens next</p>
        <p className="mt-1">
          Launchpad builds the Dockerfile from your repository, pushes the image to your registry and rolls it out. You can follow each stage on the application page.
        </p>
        <p className="mt-2">Pushes to the branch can redeploy it once you add the webhook.</p>
      </div>
    </aside>
  );
}
