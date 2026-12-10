import { Box, Check, CloudUpload, GitCommitHorizontal, Server } from 'lucide-react';

const STEPS = [
  { icon: GitCommitHorizontal, title: 'git push origin main', detail: 'commit 3f9a2c1' },
  { icon: Box, title: 'Build image from Dockerfile', detail: 'on Launchpad’s builders' },
  { icon: CloudUpload, title: 'Push image to ECR', detail: 'the registry in your account' },
  { icon: Server, title: 'Running on ECS Fargate', detail: 'your AWS account, us-east-1' },
];

export function DeployIllustration() {
  return (
    <figure className="dv min-w-0">
      <div className="overflow-hidden rounded-xl border border-border bg-card/90 shadow-popover backdrop-blur-sm">
        <div className="flex items-center justify-between gap-3 border-b border-border px-4 py-3">
          <span className="font-mono text-xs text-muted-foreground">deploy · api · main</span>
          <span className="rounded-sm border border-warning/45 px-1.5 py-px font-mono text-[0.6875rem] text-warning">Illustration</span>
        </div>
        <ol className="relative px-4 py-5">
          <span aria-hidden="true" className="dv-rail absolute bottom-9 left-[2.05rem] top-9 w-px bg-brand/50" />
          {STEPS.map((s, i) => (
            <li
              key={s.title}
              className="dv-step relative flex items-center gap-3 py-2.5"
              style={{ '--i': i } as React.CSSProperties}
            >
              <span className="relative z-10 flex size-8 shrink-0 items-center justify-center rounded-full border border-border bg-surface-2 text-muted-foreground">
                <s.icon className="size-4" aria-hidden="true" />
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium text-foreground">{s.title}</span>
                <span className="block truncate text-xs text-muted-foreground">{s.detail}</span>
              </span>
              <span className="dv-done flex size-5 shrink-0 items-center justify-center rounded-full bg-success/15 text-success">
                <Check className="size-3" aria-hidden="true" />
              </span>
            </li>
          ))}
        </ol>
      </div>
      <figcaption className="mt-2 text-xs text-muted-foreground">
        Illustration of one deploy. Made-up app, commit and region; not live data.
      </figcaption>
    </figure>
  );
}
