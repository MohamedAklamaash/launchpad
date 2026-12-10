import { cn } from '@/lib/utils';

const APPS = [
  { name: 'api', branch: 'main', sha: '3f9a2c1', state: 'Active', tone: 'success' },
  { name: 'web', branch: 'main', sha: 'b81d07e', state: 'Building', tone: 'brand' },
  { name: 'worker', branch: 'release', sha: '0c44e9a', state: 'Active', tone: 'success' },
] as const;

export function ProductSketch() {
  return (
    <figure className="min-w-0">
      <div className="overflow-hidden rounded-lg border border-border bg-card shadow-popover">
        <div className="flex items-center justify-between gap-3 border-b border-border bg-surface-1 px-3 py-2.5">
          <span className="text-xs text-muted-foreground">Infrastructure / production</span>
          <span className="rounded-sm border border-warning/45 px-1.5 py-px font-mono text-[0.6875rem] text-warning">Illustration</span>
        </div>
        <dl className="grid gap-px bg-border sm:grid-cols-3">
          {[
            ['AWS account', '1111 2222 3333'],
            ['Region', 'us-east-1'],
            ['Compute', 'ECS Fargate'],
          ].map(([k, v]) => (
            <div key={k} className="bg-card px-4 py-3">
              <dt className="text-xs text-muted-foreground">{k}</dt>
              <dd className="mt-0.5 font-mono text-xs text-foreground">{v}</dd>
            </div>
          ))}
        </dl>
        <table className="w-full border-t border-border text-xs">
          <thead className="text-muted-foreground">
            <tr>
              <th scope="col" className="px-4 py-2 text-left font-normal">Application</th>
              <th scope="col" className="hidden px-4 py-2 text-left font-normal sm:table-cell">Branch</th>
              <th scope="col" className="hidden px-4 py-2 text-left font-normal sm:table-cell">Commit</th>
              <th scope="col" className="px-4 py-2 text-left font-normal">Status</th>
            </tr>
          </thead>
          <tbody>
            {APPS.map((a) => (
              <tr key={a.name} className="border-t border-border">
                <td className="px-4 py-2.5 font-medium text-foreground">{a.name}</td>
                <td className="hidden px-4 py-2.5 font-mono text-muted-foreground sm:table-cell">{a.branch}</td>
                <td className="hidden px-4 py-2.5 font-mono text-muted-foreground sm:table-cell">{a.sha}</td>
                <td className="px-4 py-2.5 text-foreground">
                  <span className="flex items-center gap-1.5">
                    <span className={cn('size-1.5 rounded-full', a.tone === 'success' ? 'bg-success' : 'bg-brand')} aria-hidden="true" />
                    {a.state}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <figcaption className="mt-2 text-xs text-muted-foreground">
        Illustration of the dashboard. Made-up account, apps and commits; not live data.
      </figcaption>
    </figure>
  );
}
