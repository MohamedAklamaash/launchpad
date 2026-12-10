import type { Metadata } from 'next';
import Link from 'next/link';
import { ViewTransition } from 'react';
import { ArrowRight, ArrowUpRight, ChevronDown } from 'lucide-react';
import { AuthRedirect } from '@/components/landing/auth-redirect';
import { CodeBlock, ProofChips } from '@/components/landing/blocks';
import { ByocStrip } from '@/components/landing/byoc-strip';
import { DeployIllustration } from '@/components/landing/deploy-illustration';
import { SiteFooter, SiteHeader, container } from '@/components/landing/site-chrome';
import { buttonVariants } from '@/components/ui/button-variants';
import { BENEFITS, LINKS, ONBOARDING_COMMAND, STEPS } from '@/lib/landing-content';
import { ORGS_ENABLED } from '@/lib/orgs-enabled';
import { cn } from '@/lib/utils';

export const metadata: Metadata = {
  title: { absolute: 'Launchpad: bring your own cloud' },
};

const link = 'inline-flex items-center gap-1 font-medium text-brand underline-offset-4 hover:underline';

function Hero() {
  return (
    <div className="relative isolate overflow-clip">
      <div aria-hidden="true" className="hero-glow" />
    <section
      aria-labelledby="hero-title"
      className={cn(container, 'grid gap-14 pb-20 pt-16 sm:pb-24 sm:pt-24 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)] lg:items-center lg:gap-16')}
    >
      <div className="min-w-0">
        <p className="reveal font-mono text-xs text-brand">BYOC · bring your own cloud</p>
        <h1 id="hero-title" className="rise mt-4 text-5xl font-semibold leading-[1.02] tracking-tight sm:text-6xl lg:text-7xl">
          Deploy to your own AWS account.
        </h1>
        <p className="reveal reveal-2 mt-6 max-w-xl text-lg text-muted-foreground sm:text-xl">
          Push to GitHub and Launchpad ships it into your AWS. We never host your apps.
        </p>
        <div className="reveal reveal-3 mt-10 flex flex-wrap items-center gap-3">
          <Link href="/login" className={cn(buttonVariants({ size: 'lg' }), 'lift-sm')}>
            Sign in with GitHub
            <ArrowRight className="size-4" aria-hidden="true" />
          </Link>
          <a href="#how-it-works" className={cn(buttonVariants({ variant: 'outline', size: 'lg' }), 'lift-sm border-foreground/25')}>
            See how it works
          </a>
        </div>

      <details className="smooth group reveal reveal-3 mt-12">
        <summary className="inline-flex items-center gap-2 text-sm text-muted-foreground transition-colors hover:text-foreground marker:content-none">
          <ChevronDown className="size-4 transition-transform duration-200 group-open:rotate-180" aria-hidden="true" />
          The one command that connects your account
        </summary>
        <div className="mt-4">
          <CodeBlock title="Run in your AWS account (the dashboard fills in the values)" code={ONBOARDING_COMMAND} />
          <a href={LINKS.script} target="_blank" rel="noopener noreferrer" className={cn(link, 'mt-3 text-xs')}>
            View script source
            <ArrowUpRight className="size-3.5" aria-hidden="true" />
          </a>
        </div>
      </details>
      </div>
      <div className="reveal reveal-3 min-w-0">
        <DeployIllustration />
      </div>
    </section>
    </div>
  );
}

function Benefits() {
  const items = BENEFITS.filter((b) => ORGS_ENABLED || !b.orgsOnly);
  return (
    <section aria-label="What you get" className="border-t border-border bg-surface-1 py-20 sm:py-28">
      <ul className={cn(container, 'sd-stagger grid gap-4 sm:grid-cols-2')}>
        {items.map((b, i) => (
          <li key={b.title} className="lift rounded-xl border border-border bg-card p-7 sm:p-8" style={{ '--i': i % 2 } as React.CSSProperties}>
            <h2 className="text-xl font-semibold tracking-tight text-foreground sm:text-2xl">{b.title}</h2>
            <p className="mt-3 text-base text-muted-foreground">{b.body}</p>
            {b.proof && (
              <div className="mt-5">
                <ProofChips tags={b.proof} />
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

function HowItWorks() {
  return (
    <section id="how-it-works" aria-labelledby="how-title" className="border-t border-border py-20 sm:py-28">
      <div className={container}>
        <h2 id="how-title" className="text-3xl font-semibold tracking-tight sm:text-4xl">How it works</h2>
        <ol className="sd-stagger mt-12 grid gap-10 sm:grid-cols-3 sm:gap-8">
          {STEPS.map((s, i) => (
            <li key={s.title} style={{ '--i': i } as React.CSSProperties}>
              <span className="font-mono text-sm text-brand">0{i + 1}</span>
              <h3 className="mt-2 text-xl font-semibold tracking-tight text-foreground">{s.title}</h3>
              <p className="mt-2 text-base text-muted-foreground">{s.body}</p>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}

function FinePrint() {
  return (
    <section aria-labelledby="free-title" className="border-t border-border bg-surface-1 py-16 sm:py-20">
      <div className={cn(container, 'sd flex flex-col gap-6 sm:flex-row sm:items-end sm:justify-between')}>
        <div className="max-w-xl">
          <h2 id="free-title" className="text-2xl font-semibold tracking-tight sm:text-3xl">Free for now.</h2>
          <p className="mt-3 text-base text-muted-foreground">
            You pay AWS directly for what runs in your account. We will give notice before any charge is introduced.{' '}
            <Link href="/pricing" className={link}>Pricing</Link>
          </p>
          <p className="mt-3 text-sm text-muted-foreground">
            Early access: tested end to end on simulated AWS and validated on one real AWS account. Every permission the role gets is
            published.
          </p>
        </div>
        <Link href="/security" className={cn(buttonVariants({ variant: 'outline', size: 'lg' }), 'lift-sm shrink-0 border-foreground/25')}>
          Security &amp; permissions
          <ArrowRight className="size-4" aria-hidden="true" />
        </Link>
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
          <ByocStrip />
          <Benefits />
          <HowItWorks />
          <FinePrint />
        </main>
      </ViewTransition>
      <SiteFooter />
    </div>
  );
}
