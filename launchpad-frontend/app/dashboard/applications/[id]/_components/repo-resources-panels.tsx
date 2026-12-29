import { Application } from '@/types/application';
import { computeMachineSizes } from '@/lib/cloud-providers';
import { Panel } from './panel';

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[6.5rem_minmax(0,1fr)] items-baseline gap-3">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="data min-w-0 truncate">{children}</dd>
    </div>
  );
}

export function RepoResourcesPanels({ app, computeType }: { app: Application; computeType?: string }) {
  const machineSize = computeMachineSizes(computeType ?? '').find((m) => m.id === app.machine_size);
  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <Panel title="Repository">
        <dl className="space-y-2.5">
          <div className="grid grid-cols-[6.5rem_minmax(0,1fr)] items-baseline gap-3">
            <dt className="text-xs text-muted-foreground">URL</dt>
            <dd className="min-w-0">
              <a href={app.url} target="_blank" rel="noopener noreferrer"
                className="data break-all rounded-sm text-brand hover:underline">{app.url}</a>
            </dd>
          </div>
          <Row label="Branch">{app.branch}</Row>
          <Row label="Dockerfile">{app.dockerfile_path}</Row>
          {app.build_context && <Row label="Build context">{app.build_context}</Row>}
        </dl>
      </Panel>

      <Panel title="Resources">
        <dl className="space-y-2.5">
          {machineSize && <Row label="Machine size">{`${machineSize.id} · ${machineSize.vcpu} vCPU · ${machineSize.memoryGb} GB`}</Row>}
          {(!app.kind || app.kind === 'web') && <Row label="Port">{String(app.port)}</Row>}
        </dl>
      </Panel>
    </div>
  );
}
