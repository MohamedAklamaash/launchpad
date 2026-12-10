import { Cloud, Github, Rocket } from 'lucide-react';
import { container } from '@/components/landing/site-chrome';
import { cn } from '@/lib/utils';

const NODES = [
  { icon: Github, title: 'Your GitHub', detail: 'your code' },
  { icon: Rocket, title: 'Launchpad', detail: 'builds and deploys' },
  { icon: Cloud, title: 'Your cloud account', detail: 'where your apps run', yours: true },
];

const half = 'left-12 sm:left-20';
const halfRight = 'right-12 sm:right-20';

export function ByocStrip() {
  return (
    <section aria-labelledby="byoc-title" className="border-t border-border py-14 sm:py-20">
      <div className={cn(container, 'byoc')}>
        <h2 id="byoc-title" className="sr-only">
          From your GitHub, through Launchpad, to your cloud account
        </h2>
        <div className="relative mx-auto max-w-3xl">
          <span aria-hidden="true" className={cn('absolute top-6 h-px bg-border', half, 'right-1/2')}>
            <span className="byoc-line block h-px w-full bg-brand" style={{ '--i': 0 } as React.CSSProperties} />
          </span>
          <span aria-hidden="true" className={cn('absolute top-6 h-px bg-border', halfRight, 'left-1/2')}>
            <span className="byoc-line block h-px w-full bg-brand" style={{ '--i': 1 } as React.CSSProperties} />
          </span>
          <ol className="relative flex items-start justify-between">
            {NODES.map((n) => (
              <li key={n.title} className="flex w-24 flex-col items-center text-center sm:w-40">
                <span
                  className={cn(
                    'flex size-12 items-center justify-center rounded-xl border bg-card',
                    n.yours ? 'border-brand text-brand' : 'border-border text-muted-foreground',
                  )}
                >
                  <n.icon className="size-5" aria-hidden="true" />
                </span>
                <span className="mt-3 text-sm font-medium text-foreground">{n.title}</span>
                <span className="mt-0.5 text-xs text-muted-foreground">{n.detail}</span>
              </li>
            ))}
          </ol>
        </div>
      </div>
    </section>
  );
}
