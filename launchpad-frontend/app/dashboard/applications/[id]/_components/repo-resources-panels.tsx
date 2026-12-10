import { Application } from '@/types/application';
import { Panel } from './panel';

export function RepoResourcesPanels({ app }: { app: Application }) {
  return (
    <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
      <Panel title="Repository">
        <dl className="space-y-2.5">
          <div className="flex items-start justify-between gap-4">
            <dt className="shrink-0 text-xs text-muted-foreground">URL</dt>
            <dd className="text-right">
              <a href={app.url} target="_blank" rel="noopener noreferrer"
                className="break-all rounded-sm font-mono text-xs text-brand hover:underline">{app.url}</a>
            </dd>
          </div>
          {[['Branch', app.branch], ['Dockerfile', app.dockerfile_path], ...(app.build_context ? [['Build context', app.build_context]] : [])].map(([k, v]) => (
            <div key={k} className="flex items-center justify-between gap-4">
              <dt className="text-xs text-muted-foreground">{k}</dt>
              <dd className="truncate font-mono text-xs text-foreground">{v}</dd>
            </div>
          ))}
        </dl>
      </Panel>

      <Panel title="Resources">
        <dl className="space-y-2.5">
          {[['CPU', `${app.cpu} vCPU`], ['Memory', `${app.memory} GB`], ['Port', String(app.port)]].map(([k, v]) => (
            <div key={k} className="flex items-center justify-between">
              <dt className="text-xs text-muted-foreground">{k}</dt>
              <dd className="font-mono text-xs text-foreground">{v}</dd>
            </div>
          ))}
        </dl>
      </Panel>
    </div>
  );
}
