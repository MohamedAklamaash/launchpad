import type { Metadata } from 'next';
import { ViewTransition } from 'react';
import Link from 'next/link';
import { SiteFooter, SiteHeader, container } from '@/components/landing/site-chrome';
import { STATUS_AS_OF } from '@/lib/landing-content';
import { cn } from '@/lib/utils';

export const metadata: Metadata = {
  title: 'Pricing',
  description: 'Launchpad pricing is not set yet. Your AWS bill is yours, paid to AWS directly.',
};

export default function PricingPage() {
  return (
    <div className="landing min-h-dvh bg-background text-foreground">
      <SiteHeader />
      <ViewTransition>
      <main className={cn(container, 'py-14 sm:py-20')}>
        <div className="max-w-2xl">
          <p className="font-mono text-xs text-brand">Pricing · as of <time dateTime={STATUS_AS_OF}>{STATUS_AS_OF}</time></p>
          <h1 className="mt-2 text-3xl font-semibold tracking-tight sm:text-4xl">Pricing is not set yet.</h1>
          <p className="mt-4 text-base text-muted-foreground">
            Launchpad is in early access and nothing is charged for it today. We will announce pricing and give notice before any charge begins.
          </p>
        </div>

        <section aria-labelledby="aws-bill" className="mt-14 max-w-2xl rounded-lg border border-border bg-card p-6">
          <h2 id="aws-bill" className="text-lg font-semibold tracking-tight text-foreground">The one thing that is decided: your AWS bill is yours</h2>
          <p className="mt-3 text-sm text-muted-foreground">
            Everything Launchpad builds runs in your AWS account, so AWS bills you directly, at AWS prices. Launchpad does not resell AWS.
          </p>
          <ul className="mt-4 list-disc space-y-1.5 pl-5 text-sm text-muted-foreground">
            <li>A NAT gateway and an Application Load Balancer are billed from the moment an infrastructure is provisioned, even with nothing deployed.</li>
            <li>Containers, databases, logs and storage are billed by AWS as you use them.</li>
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
