import type { Metadata } from 'next';
import { ViewTransition } from 'react';
import Link from 'next/link';
import { SiteFooter, SiteHeader, container } from '@/components/landing/site-chrome';
import { cn } from '@/lib/utils';

export const metadata: Metadata = {
  title: 'Pricing',
  alternates: { canonical: '/pricing' },
  description: 'Launchpad is free during this period. You pay your cloud provider directly for the resources in your account. We will give notice before any charge is introduced.',
};

export default function PricingPage() {
  return (
    <div className="landing min-h-dvh bg-background text-foreground">
      <SiteHeader />
      <ViewTransition>
      <main className={cn(container, 'py-14 sm:py-20')}>
        <div className="max-w-2xl">
          <p className="font-mono text-xs text-brand">Pricing</p>
          <h1 className="mt-2 text-3xl font-semibold tracking-tight sm:text-4xl">Launchpad is free during this period.</h1>
          <p className="mt-4 text-base text-muted-foreground">
            There are no plans, tiers or payment details to enter. This is not a promise that it stays free: if we ever introduce a charge, we
            will give notice before it begins.
          </p>
        </div>

        <section aria-labelledby="aws-bill" className="mt-14 max-w-2xl rounded-lg border border-border bg-card p-6">
          <h2 id="aws-bill" className="text-lg font-semibold tracking-tight text-foreground">What you do pay: your own cloud bill</h2>
          <p className="mt-3 text-sm text-muted-foreground">
            Everything Launchpad builds runs in your own AWS account, so AWS bills you directly, at its prices. Google Cloud and Azure are in Preview and create no real resources yet. Launchpad does not resell cloud capacity.
          </p>
          <ul className="mt-4 list-disc space-y-1.5 pl-5 text-sm text-muted-foreground">
            <li>On AWS, a NAT gateway and an Application Load Balancer are billed from the moment an infrastructure is provisioned, even with nothing deployed.</li>
            <li>Containers, databases, logs and storage are billed by your cloud provider as you use them.</li>
            <li>An EKS infrastructure adds the EKS control plane, about $72 a month.</li>
          </ul>
          <p className="mt-4 text-sm text-muted-foreground">
            Deleting an infrastructure from the dashboard tears these resources down so they stop billing.
          </p>
        </section>

        <p className="mt-10 text-sm text-muted-foreground">
          Questions about cost exposure? The <Link href="/security" className="font-medium text-brand underline-offset-4 hover:underline">security page</Link> lists everything the role can create.
        </p>
      </main>
      </ViewTransition>
      <SiteFooter />
    </div>
  );
}
