import { PreviewChip, ProviderMark } from '@/components/provider-mark';
import { container } from '@/components/landing/site-chrome';
import { PROVIDER_ADAPTERS } from '@/lib/providers';
import { cn } from '@/lib/utils';
import { COMPUTE_KINDS } from '@/lib/cloud-providers';


export function CloudsMatrix() {
  const preview = PROVIDER_ADAPTERS.filter((a) => a.previewByDefault).map((a) => a.label);
  const ga = PROVIDER_ADAPTERS.filter((a) => !a.previewByDefault).map((a) => a.label);
  return (
    <section id="clouds" aria-labelledby="clouds-title" className="border-t border-border py-16 sm:py-24">
      <div className={container}>
        <div className="max-w-2xl">
          <p className="eyebrow">Clouds</p>
          <h2 id="clouds-title" className="mt-2 text-3xl font-semibold text-foreground">
            One flow, your choice of cloud and compute.
          </h2>
          <p className="mt-3 text-base text-muted-foreground">
            Pick a provider and a compute target when you create an infrastructure. The target cannot be changed afterwards.
          </p>
        </div>

        <div className="sd mt-10 overflow-hidden rounded-lg border border-border bg-card">
          <div
            aria-hidden="true"
            className="hidden grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)_minmax(0,1.2fr)] gap-6 border-b border-border bg-surface-1 px-5 py-2.5 text-xs font-medium text-muted-foreground md:grid"
          >
            <span>Cloud</span>
            <span>Compute</span>
            <span>Managed databases</span>
          </div>
          <ul className="divide-y divide-border">
            {PROVIDER_ADAPTERS.map((a) => (
              <li key={a.id} className="grid gap-x-6 gap-y-4 px-5 py-5 md:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)_minmax(0,1.2fr)]">
                <div className="min-w-0">
                  <h3 className="flex flex-wrap items-center gap-2.5 text-lg font-semibold text-foreground">
                    <ProviderMark provider={a.id} size={24} />
                    {a.label}
                    {a.previewByDefault && <PreviewChip />}
                  </h3>
                  <p className="mt-2 text-sm text-muted-foreground">{a.blurb}</p>
                </div>
                <div className="min-w-0">
                  <p className="text-xs font-medium text-muted-foreground md:sr-only">Compute</p>
                  <ul className="mt-1.5 space-y-2 md:mt-0">
                    {Object.entries(a.compute).map(([id, c]) => (
                      <li key={id} className="text-sm">
                        <span className="font-medium text-foreground">{c.label}</span>
                        <span className="text-muted-foreground"> · {COMPUTE_KINDS[c.kind].label}</span>
                        {c.preview && !a.previewByDefault && <PreviewChip className="ml-2" />}
                        {c.provisionMinutes && (
                          <span className={cn('data block text-muted-foreground')}>{c.provisionMinutes} min to provision</span>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
                <div className="min-w-0">
                  <p className="text-xs font-medium text-muted-foreground md:sr-only">Managed databases</p>
                  <ul className="mt-1.5 space-y-1 text-sm text-foreground md:mt-0">
                    {Object.entries(a.databases).map(([id, d]) => (
                      <li key={id}>{d.label}</li>
                    ))}
                  </ul>
                </div>
              </li>
            ))}
          </ul>
        </div>

        {preview.length > 0 && (
          <p className="mt-5 max-w-2xl text-sm text-muted-foreground">
            <span className="font-medium text-foreground">{preview.join(' and ')}</span> {preview.length === 1 ? 'is' : 'are'} in Preview: tested with
            stubbed cloud tools and simulated provisioning, opened for real accounts only when the operator turns them on, and not yet verified on one.{ga.length > 0 && ` Use ${ga.join(' or ')} for anything real.`}
          </p>
        )}
      </div>
    </section>
  );
}
