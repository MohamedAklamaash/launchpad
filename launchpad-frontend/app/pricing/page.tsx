import type { Metadata } from 'next';
import { ViewTransition } from 'react';
import Link from 'next/link';
import { SiteFooter, SiteHeader, container } from '@/components/landing/site-chrome';
import { COMPUTE_REGISTRY, adapterFor, DEFAULT_PROVIDER } from '@/lib/providers';
import { cn } from '@/lib/utils';
import { GA_ACCOUNT_NOUNS, GA_LABELS, PREVIEW_LABELS, PREVIEW_VERB } from '@/lib/landing-content';

export const metadata: Metadata = {
  title: 'Pricing',
  alternates: { canonical: '/pricing' },
  description: 'Launchpad is free during this period. You pay your cloud provider directly for the resources in your account. We will give notice before any charge is introduced.',
};

const link = 'font-medium text-brand underline-offset-4 hover:underline';

export default function PricingPage() {
  const home = adapterFor(DEFAULT_PROVIDER).label;
  const k8s = Object.values(COMPUTE_REGISTRY).find((c) => c?.kind === 'kubernetes' && c.provider === DEFAULT_PROVIDER);

  return (
    <div className="landing min-h-dvh bg-background text-foreground">
      <SiteHeader />
      <ViewTransition>
        <main className={cn(container, 'py-14 sm:py-20')}>
          <div className="reveal max-w-2xl">
            <p className="eyebrow">Pricing</p>
            <h1 className="mt-2 text-4xl font-semibold">Launchpad is free during this period.</h1>
            <p className="mt-4 text-base text-muted-foreground">
              There are no plans, tiers or payment details to enter. This is not a promise that it stays free: if we ever introduce a charge, we
              will give notice before it begins.
            </p>
          </div>

          <section aria-labelledby="aws-bill" className="mt-14 max-w-2xl">
            <h2 id="aws-bill" className="text-xl font-semibold text-foreground">What you do pay: your own cloud bill</h2>
            <p className="mt-3 text-sm text-muted-foreground">
              Everything Launchpad builds runs in your own {GA_ACCOUNT_NOUNS}, so {GA_LABELS} bills you directly, at its prices.{' '}
              {PREVIEW_LABELS} {PREVIEW_VERB} in Preview and create no real resources yet. Launchpad does not resell cloud capacity.
            </p>
            <ul className="mt-5 divide-y divide-border rounded-lg border border-border bg-card text-sm text-muted-foreground">
              <li className="px-4 py-3">On {home}, a NAT gateway and an Application Load Balancer are billed from the moment an infrastructure is provisioned, even with nothing deployed.</li>
              <li className="px-4 py-3">Containers, image builds (CodeBuild minutes in your account), image storage, CloudFront traffic, logs and any databases you add are billed by your cloud provider as you use them.</li>
              {k8s && <li className="px-4 py-3">{k8s.label} compute adds the cluster control plane, about $72 a month.</li>}
            </ul>
            <p className="mt-4 text-sm text-muted-foreground">
              Deleting an infrastructure from the dashboard tears these resources down so they stop billing.
            </p>
          </section>

          <p className="mt-10 text-sm text-muted-foreground">
            The full list of cost drivers is in <Link href="/docs/concepts#costs" className={link}>Concepts</Link>, and the{' '}
            <Link href="/security" className={link}>security page</Link> lists everything the role can create.
          </p>
        </main>
      </ViewTransition>
      <SiteFooter />
    </div>
  );
}
