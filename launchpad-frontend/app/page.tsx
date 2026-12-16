import type { Metadata } from 'next';
import Link from 'next/link';
import { ViewTransition } from 'react';
import { ArrowRight, ArrowUpRight } from 'lucide-react';
import { AuthRedirect } from '@/components/landing/auth-redirect';
import { CodeBlock } from '@/components/landing/blocks';
import { CloudsMatrix } from '@/components/landing/clouds-matrix';
import { CloudsStrip } from '@/components/landing/clouds-strip';
import { DeployIllustration } from '@/components/landing/deploy-illustration';
import { SiteFooter, SiteHeader, container } from '@/components/landing/site-chrome';
import { buttonVariants } from '@/components/ui/button-variants';
import { BENEFITS, GA_ACCOUNT_NOUNS, PREVIEW_LABELS, PREVIEW_VERB, FIT, LINKS, ONBOARDING_COMMAND, STEPS } from '@/lib/landing-content';
import { ORGS_ENABLED } from '@/lib/orgs-enabled';
import { adapterFor, DEFAULT_PROVIDER } from '@/lib/providers';
import { cn } from '@/lib/utils';

export const metadata: Metadata = {
  title: { absolute: 'Launchpad: bring your own cloud' },
  alternates: { canonical: '/' },
};

const link = 'inline-flex items-center gap-1 font-medium text-brand underline-offset-4 hover:underline';

function Hero() {
  return (
    <div className="relative isolate overflow-clip">
      <div
        aria-hidden="true"
        className="dot-grid absolute inset-0 -z-10 [mask-image:linear-gradient(to_bottom,black,transparent_85%)]"
      />
      <section
        aria-labelledby="hero-title"
        className={cn(container, 'grid gap-12 pb-16 pt-14 sm:pb-24 sm:pt-20 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)] lg:items-center lg:gap-16')}
      >
        <div className="min-w-0">
          <p className="reveal eyebrow">Bring your own cloud</p>
          <h1 id="hero-title" className="reveal reveal-2 mt-4 text-4xl font-semibold sm:text-5xl">
            Deploy to your own cloud account.
          </h1>
          <p className="reveal reveal-2 mt-5 max-w-xl text-base text-muted-foreground sm:text-lg">
            Push to GitHub and your app is built and run in your own {GA_ACCOUNT_NOUNS}, behind an HTTPS URL that lives there too.{' '}
            {PREVIEW_LABELS} {PREVIEW_VERB} in Preview. The apps, the data and the cloud bill stay yours; Launchpad is only the dashboard
            that drives it.
          </p>
          <div className="reveal reveal-3 mt-8 flex flex-wrap items-center gap-3">
            <Link href="/login" className={buttonVariants({ size: 'lg' })}>
              Sign in with GitHub
              <ArrowRight className="size-4" aria-hidden="true" />
            </Link>
            <a href="#how-it-works" className={buttonVariants({ variant: 'outline', size: 'lg' })}>
              See how it works
            </a>
          </div>
          <CloudsStrip className="reveal reveal-3 mt-8" />
        </div>
        <div className="reveal reveal-3 min-w-0">
          <DeployIllustration />
        </div>
      </section>
    </div>
  );
}

function HowItWorks() {
  const adapter = adapterFor(DEFAULT_PROVIDER);
  return (
    <section id="how-it-works" aria-labelledby="how-title" className="border-t border-border bg-surface-1 py-16 sm:py-24">
      <div className={cn(container, 'grid gap-12 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)] lg:gap-16')}>
        <div className="min-w-0">
          <p className="eyebrow">How it works</p>
          <h2 id="how-title" className="mt-2 text-3xl font-semibold">Three steps, one script.</h2>
          <ol className="relative mt-10 space-y-8">
            <span aria-hidden="true" className="absolute bottom-3 left-[0.6875rem] top-3 w-px bg-border" />
            {STEPS.map((s, i) => (
              <li key={s.title} className="sd relative flex gap-4">
                <span className="relative z-10 flex size-[1.375rem] shrink-0 items-center justify-center rounded-full border border-border bg-card font-mono text-2xs tabular text-muted-foreground">
                  {i + 1}
                </span>
                <div className="min-w-0">
                  <h3 className="text-lg font-semibold text-foreground">{s.title}</h3>
                  <p className="mt-1.5 text-sm text-muted-foreground">{s.body}</p>
                </div>
              </li>
            ))}
          </ol>
        </div>
        <div className="sd min-w-0 self-start">
          <CodeBlock title={`Run in your ${adapter.accountNoun} (the dashboard fills in the values)`} code={ONBOARDING_COMMAND} className="bg-card" />
          <p className="mt-3 text-xs text-muted-foreground">
            The same script connects the account the first time and refreshes the policy later. The dashboard fills in your ids and a
            one-time token.
          </p>
          <a href={LINKS.script} target="_blank" rel="noopener noreferrer" className={cn(link, 'mt-3 text-xs')}>
            View script source
            <ArrowUpRight className="size-3.5" aria-hidden="true" />
          </a>
        </div>
      </div>
    </section>
  );
}

function Benefits() {
  const items = BENEFITS.filter((b) => ORGS_ENABLED || !b.orgsOnly);
  return (
    <section aria-labelledby="benefits-title" className="border-t border-border py-16 sm:py-24">
      <div className={container}>
        <div className="max-w-2xl">
          <p className="eyebrow">What you get</p>
          <h2 id="benefits-title" className="mt-2 text-3xl font-semibold">A deploy pipeline you do not have to build.</h2>
        </div>
        <ul className="sd mt-10 grid divide-y divide-border overflow-hidden rounded-lg border border-border bg-card sm:grid-cols-2 sm:divide-y-0">
          {items.map((b, i) => (
            <li
              key={b.title}
              className={cn('p-6 sm:p-7', i >= 2 && 'sm:border-t sm:border-border', i % 2 === 1 && 'sm:border-l sm:border-border')}
            >
              <h3 className="text-lg font-semibold text-foreground">{b.title}</h3>
              <p className="mt-2 text-sm text-muted-foreground">{b.body}</p>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

function FinePrint() {
  return (
    <section aria-labelledby="free-title" className="border-t border-border bg-surface-1 py-16 sm:py-24">
      <div className={cn(container, 'grid gap-12 lg:grid-cols-2 lg:gap-16')}>
        <div className="sd min-w-0">
          <p className="eyebrow">Pricing</p>
          <h2 id="free-title" className="mt-2 text-3xl font-semibold">Free for now.</h2>
          <p className="mt-3 max-w-md text-base text-muted-foreground">
            You pay your cloud provider directly for what runs in your account. We will give notice before any charge is introduced.
          </p>
          <p className="mt-3 max-w-md text-sm text-muted-foreground">Every permission Launchpad asks for is published in full.</p>
          <div className="mt-6 flex flex-wrap items-center gap-3">
            <Link href="/security" className={buttonVariants({ size: 'lg' })}>
              Security &amp; permissions
              <ArrowRight className="size-4" aria-hidden="true" />
            </Link>
            <Link href="/pricing" className={buttonVariants({ variant: 'outline', size: 'lg' })}>Pricing</Link>
          </div>
        </div>
        <div className="sd min-w-0">
          <h3 className="text-lg font-semibold text-foreground">Not for you yet if</h3>
          <ul className="mt-4 divide-y divide-border rounded-lg border border-border bg-card">
            {FIT.notYet.map((t) => (
              <li key={t} className="px-4 py-3 text-sm text-muted-foreground">{t}</li>
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}

export default function LandingPage() {
  return (
    <div className="landing min-h-dvh bg-background text-foreground">
      <AuthRedirect />
      <SiteHeader />
      <ViewTransition>
        <main>
          <Hero />
          <CloudsMatrix />
          <HowItWorks />
          <Benefits />
          <FinePrint />
        </main>
      </ViewTransition>
      <SiteFooter />
    </div>
  );
}
