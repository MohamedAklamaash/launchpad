import type { Metadata } from 'next';
import Link from 'next/link';
import { ViewTransition } from 'react';
import { ArrowRight, ArrowUpRight } from 'lucide-react';
import { AuthRedirect } from '@/components/landing/auth-redirect';
import { CloudsMatrix } from '@/components/landing/clouds-matrix';
import { Faq } from '@/components/landing/detail-sections';
import { ProductFrame } from '@/components/landing/product-frame';
import { SiteFooter, SiteHeader, container } from '@/components/landing/site-chrome';
import { WorksWith } from '@/components/landing/works-with';
import { buttonVariants } from '@/components/ui/button-variants';
import { CommandBlock } from '@/components/ui/command-block';
import { COST_LINES, DOORS, FIT, GA_ACCOUNT_NOUNS, GA_LABELS, LINKS, ONBOARDING_COMMAND, BETA_LABELS, BETA_VERB, STEPS } from '@/lib/landing-content';
import { adapterFor, DEFAULT_PROVIDER } from '@/lib/providers';
import { productImages } from '@/lib/product-images';
import { cn } from '@/lib/utils';

export const metadata: Metadata = {
  title: { absolute: 'Launchpad: deploy from GitHub into your own cloud account' },
  alternates: { canonical: '/' },
};

const section = 'py-20 sm:py-28';
const link = 'inline-flex items-center gap-1 font-medium text-brand underline-offset-4 hover:underline';

function Hero() {
  const home = adapterFor(DEFAULT_PROVIDER);
  return (
    <section aria-labelledby="hero-title" className="border-b border-border bg-surface-1">
      <div className={cn(container, 'pt-16 sm:pt-24')}>
        <div className="mx-auto max-w-3xl text-center">
          <p className="reveal eyebrow">Deploy into your own cloud account</p>
          <h1 id="hero-title" className="reveal reveal-2 mt-4 text-4xl font-semibold sm:text-5xl lg:text-6xl">
            Push to GitHub. It runs in your {home.accountNoun}.
          </h1>
          <p className="reveal reveal-2 mx-auto mt-5 max-w-2xl text-base text-muted-foreground sm:text-lg">
            Launchpad provisions the network, cluster and HTTPS URL inside an account you own, builds every push there and rolls it
            out. You pay {GA_LABELS} directly for what runs. Launchpad is free. {BETA_LABELS} {BETA_VERB} in Beta: live and real-capable, not yet verified on a real account.
          </p>
          <div className="reveal reveal-3 mt-8 flex flex-wrap items-center justify-center gap-3">
            <Link href="/login" className={buttonVariants({ size: 'lg' })}>
              Sign in with GitHub
              <ArrowRight className="size-4" aria-hidden="true" />
            </Link>
            <a href="#costs" className={buttonVariants({ variant: 'outline', size: 'lg' })}>
              See what it costs
            </a>
          </div>
        </div>
        <ProductFrame
          className="reveal reveal-3 mx-auto mt-14 max-w-5xl sm:mt-20"
          src={productImages.overviewLight}
          alt="The Launchpad overview: six infrastructures across AWS, Google Cloud, Azure and a Kubernetes cluster, a needs-attention list, recent deployments and quick actions"
          width={1280}
          height={800}
          priority
          crop={440}
        />
      </div>
    </section>
  );
}

function Doors() {
  return (
    <section aria-label="What Launchpad does" className="border-b border-border">
      <div className={container}>
        <ul className="grid divide-y divide-border md:grid-cols-3 md:divide-x md:divide-y-0">
          {DOORS.map((d) => (
            <li key={d.title} className="py-7 md:px-7 md:first:pl-0 md:last:pr-0">
              <h2 className="text-lg font-semibold text-foreground">{d.title}</h2>
              <p className="mt-2 text-sm text-muted-foreground">{d.body}</p>
              <Link href={d.href} className={cn(link, 'mt-4 text-sm')}>
                {d.link}
                <ArrowRight className="size-3.5" aria-hidden="true" />
              </Link>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

function HowItWorks() {
  const adapter = adapterFor(DEFAULT_PROVIDER);
  return (
    <section id="how-it-works" aria-labelledby="how-title" className={cn(section, 'border-b border-border')}>
      <div className={cn(container, 'grid gap-12 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.15fr)] lg:gap-16')}>
        <div className="min-w-0">
          <p className="eyebrow">How it works</p>
          <h2 id="how-title" className="mt-2 text-3xl font-semibold">Three steps. The first one is a paste.</h2>
          <ol className="relative mt-10 space-y-8 sm:mt-14">
            <span aria-hidden="true" className="absolute bottom-3 left-[0.6875rem] top-3 w-px bg-border" />
            {STEPS.map((s, i) => (
              <li key={s.title} className="sd relative flex gap-4">
                <span className="relative z-10 flex size-[1.375rem] shrink-0 items-center justify-center rounded-full border border-border bg-card font-mono text-2xs tabular text-muted-foreground">
                  {i + 1}
                </span>
                <div className="min-w-0">
                  <h3 className="flex flex-wrap items-baseline gap-x-3 text-lg font-semibold text-foreground">
                    {s.title}
                    <span className="font-mono text-xs font-normal text-muted-foreground">{s.eta}</span>
                  </h3>
                  <p className="mt-1.5 text-sm text-muted-foreground">{s.body}</p>
                </div>
              </li>
            ))}
          </ol>
        </div>
        <div className="sd min-w-0 self-start lg:pt-14">
          <CommandBlock title={`Run in your ${adapter.accountNoun}`} label="Example onboarding command" code={ONBOARDING_COMMAND} className="bg-card" />
          <p className="mt-3 text-xs text-muted-foreground">
            The dashboard fills in your ids and a one-time token. The same script refreshes the policy later, when a new Launchpad
            feature needs a permission your role does not have yet.
          </p>
          <a href={LINKS.script} target="_blank" rel="noopener noreferrer" className={cn(link, 'mt-3 text-xs')}>
            Read the script before you run it
            <ArrowUpRight className="size-3.5" aria-hidden="true" />
          </a>
        </div>
      </div>
    </section>
  );
}

function AfterPush() {
  return (
    <section aria-labelledby="after-title" className={cn(section, 'border-b border-border bg-surface-1')}>
      <div className={container}>
        <div className="max-w-2xl">
          <p className="eyebrow">After a push</p>
          <h2 id="after-title" className="mt-2 text-3xl font-semibold">What you see while it builds, and once it is live</h2>
          <p className="mt-3 text-base text-muted-foreground">
            Every deploy is a row in the history with its commit, its build log and a one-click rollback. Logs and metrics are read from your
            account, not copied out of it.
          </p>
        </div>
        <div className="sd mt-10 grid gap-6 sm:mt-14 lg:grid-cols-2">
          <ProductFrame
            src={productImages.buildLight}
            alt="An application page during a build: queued, build, push image, roll out, live, with the build log streaming below"
            width={1280}
            height={800}
            caption="A build in progress: progress steps with the elapsed time, and the log streaming line by line."
          />
          <ProductFrame
            src={productImages.appLight}
            alt="A live application page: HTTPS URL, repository and branch, environment variables, deployment history with rollback, metrics and live logs"
            width={1280}
            height={800}
            caption="A live app: the URL, the branch it follows, its deploy history with rollback, and metrics from your account."
          />
        </div>
      </div>
    </section>
  );
}

function Costs() {
  return (
    <section id="costs" aria-labelledby="costs-title" className={cn(section, 'border-b border-border')}>
      <div className={container}>
        <div className="max-w-2xl">
          <p className="eyebrow">What it costs</p>
          <h2 id="costs-title" className="mt-2 text-3xl font-semibold">Launchpad is free. Your cloud bill is yours.</h2>
          <p className="mt-3 text-base text-muted-foreground">
            Everything runs in your {GA_ACCOUNT_NOUNS}, so {GA_LABELS} bills you at its prices. These are the lines that appear, and what
            starts each one.
          </p>
        </div>
        <div className="sd mt-10 overflow-x-auto rounded-lg border border-border sm:mt-14" role="region" aria-label="Cost lines" tabIndex={0}>
          <table className="w-full min-w-[40rem] text-left text-sm">
            <thead className="bg-surface-1 text-xs text-muted-foreground">
              <tr>
                <th scope="col" className="px-4 py-2.5 font-medium">Line</th>
                <th scope="col" className="px-4 py-2.5 font-medium">Starts</th>
                <th scope="col" className="px-4 py-2.5 font-medium">Cost</th>
                <th scope="col" className="px-4 py-2.5 font-medium">Note</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border bg-card">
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
        <p className="mt-4 text-sm text-muted-foreground">
          Figures are AWS list prices in us-east-1 at the time of writing; check your provider&apos;s pricing page. The dashboard reads
          per-app spend from Cost Explorer once cost-allocation tags are active.{' '}
          <Link href="/pricing" className={link}>Pricing</Link>
        </p>
      </div>
    </section>
  );
}

function FinePrint() {
  return (
    <section aria-labelledby="fit-title" className={cn(section, 'border-b border-border bg-surface-1')}>
      <div className={cn(container, 'grid gap-12 lg:grid-cols-2 lg:gap-16')}>
        <div className="sd min-w-0">
          <p className="eyebrow">Fit</p>
          <h2 id="fit-title" className="mt-2 text-3xl font-semibold">For teams that want the pipeline without the vendor.</h2>
          <ul className="mt-5 space-y-2 text-base text-muted-foreground">
            {FIT.for.map((t) => (
              <li key={t}>{t}</li>
            ))}
          </ul>
          <div className="mt-6 flex flex-wrap items-center gap-3">
            <Link href="/security" className={buttonVariants({ size: 'lg' })}>
              Security and permissions
              <ArrowRight className="size-4" aria-hidden="true" />
            </Link>
            <Link href="/docs" className={buttonVariants({ variant: 'outline', size: 'lg' })}>Read the docs</Link>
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
          <Doors />
          <section aria-label="Works with" className="border-b border-border py-8">
            <div className={container}>
              <WorksWith />
            </div>
          </section>
          <HowItWorks />
          <AfterPush />
          <Costs />
          <CloudsMatrix />
          <FinePrint />
          <Faq />
        </main>
      </ViewTransition>
      <SiteFooter />
    </div>
  );
}
