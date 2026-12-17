import type { Metadata } from 'next';
import { ViewTransition } from 'react';
import Link from 'next/link';
import { ArrowRight } from 'lucide-react';
import { SiteFooter, SiteHeader, container } from '@/components/landing/site-chrome';
import { buttonVariants } from '@/components/ui/button-variants';
import { COST_LINES, GA_ACCOUNT_NOUNS, GA_LABELS, BETA_LABELS, BETA_VERB } from '@/lib/landing-content';
import { cn } from '@/lib/utils';

export const metadata: Metadata = {
  title: 'Pricing',
  alternates: { canonical: '/pricing' },
  description: 'Launchpad is free. You pay your cloud provider directly for the resources in your account; this page lists each line and what starts it.',
};

const link = 'font-medium text-brand underline-offset-4 hover:underline';

const FAQ = [
  {
    q: 'Is there a paid tier?',
    a: 'No. There are no plans, seats or payment details to enter. If a charge is ever introduced we will give notice before it begins, and nothing already running in your account depends on it.',
  },
  {
    q: 'What does an idle infrastructure cost?',
    a: 'On AWS, the NAT gateway and the load balancer bill from the moment provisioning finishes, about $2.60 a day with nothing deployed. Delete the infrastructure from the dashboard and both stop.',
  },
  {
    q: 'Can I see the spend per app?',
    a: 'Yes, from Cost Explorer in your account, once cost-allocation tags are active, which takes AWS about 24 hours. On EKS the figures are estimates.',
  },
  {
    q: 'Can I use my cloud credits?',
    a: 'Yes. Everything is billed by your provider to your account, so credits apply the same way they do to anything else you run there.',
  },
] as const;

export default function PricingPage() {
  return (
    <div className="landing min-h-dvh bg-background text-foreground">
      <SiteHeader />
      <ViewTransition>
        <main>
          <section className={cn(container, 'py-16 sm:py-24')}>
            <div className="reveal grid gap-10 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] lg:items-end">
              <div className="max-w-2xl">
                <p className="eyebrow">Pricing</p>
                <h1 className="mt-2 text-4xl font-semibold sm:text-5xl">Launchpad costs nothing. Your cloud bill is the whole price.</h1>
                <p className="mt-4 text-base text-muted-foreground sm:text-lg">
                  Everything Launchpad builds runs in your {GA_ACCOUNT_NOUNS}, so {GA_LABELS} bills you directly, at its prices. Launchpad
                  does not resell capacity or sit in the data path. {BETA_LABELS} {BETA_VERB} in Beta: live and real-capable, not yet verified on a real account.
                </p>
              </div>
              <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-border bg-border lg:max-w-md lg:justify-self-end">
                <div className="bg-card px-5 py-4">
                  <dt className="text-xs text-muted-foreground">Launchpad</dt>
                  <dd className="mt-1 font-display text-4xl font-semibold tabular tracking-tight text-foreground">$0</dd>
                  <dd className="mt-1 font-mono text-xs text-muted-foreground">per month, no plans</dd>
                </div>
                <div className="bg-card px-5 py-4">
                  <dt className="text-xs text-muted-foreground">Idle infrastructure on AWS</dt>
                  <dd className="mt-1 font-display text-4xl font-semibold tabular tracking-tight text-foreground">~$2.60</dd>
                  <dd className="mt-1 font-mono text-xs text-muted-foreground">per day, billed by AWS</dd>
                </div>
              </dl>
            </div>
          </section>

          <section aria-labelledby="lines-title" className="border-t border-border bg-surface-1 py-16 sm:py-24">
            <div className={container}>
              <div className="max-w-2xl">
                <p className="eyebrow">Your cloud bill</p>
                <h2 id="lines-title" className="mt-2 text-3xl font-semibold">Every line, and what starts it</h2>
              </div>
              <div className="sd mt-10 overflow-x-auto rounded-lg border border-border bg-card sm:mt-14" role="region" aria-label="Cost lines" tabIndex={0}>
                <table className="w-full min-w-[40rem] text-left text-sm">
                  <thead className="bg-surface-1 text-xs text-muted-foreground">
                    <tr>
                      <th scope="col" className="px-4 py-2.5 font-medium">Line</th>
                      <th scope="col" className="px-4 py-2.5 font-medium">Starts</th>
                      <th scope="col" className="px-4 py-2.5 font-medium">Cost</th>
                      <th scope="col" className="px-4 py-2.5 font-medium">Note</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {COST_LINES.map((c) => (
                      <tr key={c.item}>
                        <th scope="row" className="px-4 py-3 align-top font-medium text-foreground">{c.item}</th>
                        <td className="px-4 py-3 align-top text-muted-foreground">{c.when}</td>
                        <td className="px-4 py-3 align-top font-mono text-xs tabular text-foreground">{c.cost}</td>
                        <td className="px-4 py-3 align-top text-muted-foreground">{c.note}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="mt-4 max-w-2xl text-sm text-muted-foreground">
                AWS list prices in us-east-1 at the time of writing; your provider&apos;s pricing page is the source of truth. Deleting an
                infrastructure from the dashboard tears these resources down so they stop billing. The full list of cost drivers is in{' '}
                <Link href="/docs/concepts#costs" className={link}>Concepts</Link>.
              </p>
            </div>
          </section>

          <section aria-labelledby="pricing-faq-title" className="border-t border-border py-16 sm:py-24">
            <div className={cn(container, 'grid gap-10 lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]')}>
              <div>
                <p className="eyebrow">Questions</p>
                <h2 id="pricing-faq-title" className="mt-2 text-3xl font-semibold">Before you connect an account</h2>
                <Link href="/login" className={cn(buttonVariants({ size: 'lg' }), 'mt-6')}>
                  Sign in with GitHub
                  <ArrowRight className="size-4" aria-hidden="true" />
                </Link>
              </div>
              <div className="divide-y divide-border rounded-lg border border-border bg-card">
                {FAQ.map((f) => (
                  <details key={f.q} className="smooth group px-5 py-4">
                    <summary className="flex items-center justify-between gap-4 text-sm font-medium text-foreground marker:content-none">
                      <h3>{f.q}</h3>
                      <span aria-hidden="true" className="font-mono text-muted-foreground transition-transform group-open:rotate-45">+</span>
                    </summary>
                    <p className="mt-2 text-sm text-muted-foreground">{f.a}</p>
                  </details>
                ))}
              </div>
            </div>
          </section>
        </main>
      </ViewTransition>
      <SiteFooter />
    </div>
  );
}
