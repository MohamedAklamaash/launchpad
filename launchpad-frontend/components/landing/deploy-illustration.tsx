import { Check } from 'lucide-react';
import { PreviewChip, ProviderMark } from '@/components/provider-mark';
import { adapterFor, DEFAULT_PROVIDER } from '@/lib/providers';

export function DeployIllustration() {
  const adapter = adapterFor(DEFAULT_PROVIDER);
  const compute = Object.values(adapter.compute)[0];
  const steps = [
    { title: 'git push origin main', detail: 'commit 3f9a2c1' },
    { title: 'Build image from Dockerfile', detail: 'on Launchpad’s builders' },
    { title: 'Push image to your registry', detail: `in your ${adapter.accountNoun}` },
    { title: `Running on ${compute?.label ?? adapter.label}`, detail: adapter.defaultRegion },
  ];

  return (
    <figure className="dv min-w-0" aria-label="Example deploy, from git push to running in your cloud account">
      <div className="overflow-hidden rounded-lg border border-border bg-card shadow-card">
        <div className="flex items-center justify-between gap-3 border-b border-border bg-surface-1 px-4 py-2.5">
          <span className="data truncate">api · main</span>
          <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
            <ProviderMark provider={adapter.id} size={16} />
            <span className="font-medium text-foreground/90">{adapter.label}</span>
            {adapter.previewByDefault && <PreviewChip />}
          </span>
        </div>
        <ol className="relative px-4 py-4">
          <span aria-hidden="true" className="absolute bottom-9 left-[1.6875rem] top-9 w-px bg-border" />
          <span aria-hidden="true" className="dv-rail absolute bottom-9 left-[1.6875rem] top-9 w-px bg-brand" />
          {steps.map((s, i) => (
            <li key={s.title} className="dv-step relative flex items-center gap-3.5 py-2.5" style={{ '--i': i } as React.CSSProperties}>
              <span className="relative z-10 flex size-[1.375rem] shrink-0 items-center justify-center rounded-full border border-border bg-card font-mono text-2xs tabular text-muted-foreground">
                {i + 1}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium text-foreground">{s.title}</span>
                <span className="block truncate font-mono text-xs text-muted-foreground">{s.detail}</span>
              </span>
              <span className="dv-done flex size-5 shrink-0 items-center justify-center rounded-full bg-success-soft text-success">
                <Check className="size-3" aria-hidden="true" />
                <span className="sr-only">Done</span>
              </span>
            </li>
          ))}
        </ol>
      </div>
      <figcaption className="mt-2.5 text-xs text-muted-foreground">An example. Names and values are placeholders.</figcaption>
    </figure>
  );
}
