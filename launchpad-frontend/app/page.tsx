import type { Metadata } from 'next';
import Link from 'next/link';
import { ViewTransition } from 'react';
import { ArrowRight, ArrowUpRight } from 'lucide-react';
import { AuthRedirect } from '@/components/landing/auth-redirect';
import { ArchitectureDiagram } from '@/components/landing/architecture-diagram';
import { CodeBlock, PolicyGroups, ProofChips, RolesTable, TrustPolicy } from '@/components/landing/blocks';
import { HeroGlow } from '@/components/landing/hero-glow';
import { ProductSketch } from '@/components/landing/product-sketch';
import { SectionHead, SiteFooter, SiteHeader, container } from '@/components/landing/site-chrome';
import { buttonVariants } from '@/components/ui/button-variants';
import { IAM_POLICY_SUMMARY } from '@/lib/iam-policy-summary';
import {
  COMPARISON,
  FAQ,
  FEATURES,
  FIT,
  LINKS,
  ONBOARDING_COMMAND,
  PROOF_TAGS,
  STATUS_AS_OF,
  STEPS,
} from '@/lib/landing-content';
import { ORGS_ENABLED } from '@/lib/orgs-enabled';
import { cn } from '@/lib/utils';

export const metadata: Metadata = {
  title: { absolute: 'Launchpad: deploy to your own AWS account' },
};

const section = 'border-t border-border py-20 sm:py-24';
const extLink = 'inline-flex items-center gap-1 text-sm font-medium text-brand underline-offset-4 hover:underline';

function Ext({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className={extLink}>
      {children}
      <ArrowUpRight className="size-3.5" aria-hidden="true" />
    </a>
  );
}

function Hero() {
  return (
    <div className="relative isolate overflow-clip">
      <HeroGlow />
    <section aria-labelledby="hero-title" className={cn(container, 'grid gap-12 pb-16 pt-14 sm:pt-20 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)] lg:items-center lg:gap-14 lg:pb-20')}>
      <div className="min-w-0">
        <h1 id="hero-title" className="rise text-4xl font-semibold leading-[1.05] tracking-tight sm:text-5xl lg:text-[3.4rem]">
          Deploy to your AWS account. Keep it if you leave.
        </h1>
        <p className="reveal reveal-2 mt-5 max-w-xl text-base text-muted-foreground sm:text-lg">
          Launchpad builds and ships your GitHub apps into infrastructure you own. One IAM role to grant, one export to walk away with.
        </p>
        <div className="reveal reveal-3 mt-8 flex flex-wrap items-center gap-3">
          <Link href="/login" className={buttonVariants({ size: 'lg' })}>
            Sign in with GitHub
            <ArrowRight className="size-4" aria-hidden="true" />
          </Link>
          <a href="#permissions" className={buttonVariants({ variant: 'outline', size: 'lg' })}>
            See the exact permissions
          </a>
        </div>
        <p className="reveal reveal-3 mt-4 text-xs text-muted-foreground">Or sign in with an email and password.</p>
      </div>
      <div className="reveal reveal-3 min-w-0">
        <CodeBlock title="Onboarding command, run in your AWS account" code={ONBOARDING_COMMAND} typed />
        <div className="mt-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-xs text-muted-foreground">
          <span>The dashboard fills in every value. The script is pinned to a commit.</span>
          <Ext href={LINKS.script}>View script source</Ext>
        </div>
      </div>
    </section>
    </div>
  );
}

function StatusStrip() {
  return (
    <section aria-labelledby="status-title" className="border-t border-border bg-surface-1">
      <div className={cn(container, 'flex flex-col gap-3 py-5 sm:flex-row sm:items-start sm:gap-6')}>
        <h2 id="status-title" className="flex shrink-0 items-center gap-2 text-sm font-medium text-foreground">
          <span className="size-1.5 rounded-full bg-warning" aria-hidden="true" />
          Early access
          <span className="font-mono text-xs font-normal text-muted-foreground">
            as of <time dateTime={STATUS_AS_OF}>{STATUS_AS_OF}</time>
          </span>
        </h2>
        <p className="text-sm text-muted-foreground">
          Built and tested end to end on simulated AWS. Real-AWS validation so far: one account in us-east-1 (onboarding, ECS and EKS
          provisioning, image builds, evidence pack, exit export). No customers yet. GitHub or email sign-in only. Not SOC 2 or ISO certified.{' '}
          <Link href="/security" className="font-medium text-brand underline-offset-4 hover:underline">Security details</Link>
        </p>
      </div>
    </section>
  );
}

function HowItWorks() {
  return (
    <section id="how-it-works" aria-labelledby="how-title" className={section}>
      <div className={container}>
        <SectionHead id="how-title" label="How it works" title="One script, then pushes" />
        <ol className="sd-stagger mt-12 grid gap-px overflow-hidden rounded-lg border border-border bg-border sm:grid-cols-2 lg:grid-cols-4">
          {STEPS.map((s, i) => (
            <li key={s.title} className="bg-background p-6" style={{ '--i': i } as React.CSSProperties}>
              <span className="font-mono text-xs text-brand">0{i + 1}</span>
              <h3 className="mt-3 text-base font-medium text-foreground">{s.title}</h3>
              <p className="mt-1.5 text-sm text-muted-foreground">{s.body}</p>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}

function WhatLivesWhere() {
  return (
    <section id="architecture" aria-labelledby="arch-title" className={cn(section, 'bg-surface-1')}>
      <div className={container}>
        <SectionHead id="arch-title" label="What lives where" title="Your account holds the running system">
          <p>
            Apps, images, databases, secrets, logs and Terraform state are in your AWS account. Launchpad keeps the control plane, its own
            database and the build runners. Source code passes through Launchpad’s builders; only the image lands in your registry.
          </p>
        </SectionHead>
        <div className="sd mt-12">
          <ArchitectureDiagram />
        </div>
      </div>
    </section>
  );
}

function Permissions() {
  return (
    <section id="permissions" aria-labelledby="perm-title" className={section}>
      <div className={container}>
        <div className="grid gap-10 lg:grid-cols-[minmax(0,1fr)_minmax(0,22rem)] lg:items-end">
          <SectionHead id="perm-title" label={`Permissions · Policy v${IAM_POLICY_SUMMARY.policyVersion}`} title="What the role can do, in full">
            <p>
              The policy grants iam:*, so this role is effectively an administrator of the account it lives in. The only thing standing
              between it and anyone else is the trust policy: one Launchpad IAM user, and an ExternalId equal to your infrastructure id.
            </p>
            <p className="font-medium text-foreground">We recommend a dedicated AWS account for Launchpad.</p>
          </SectionHead>
          <TrustPolicy />
        </div>
        <div className="sd mt-10">
          <PolicyGroups />
        </div>
        <div className="mt-6 flex flex-col gap-3 text-sm text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
          <p className="max-w-2xl">
            The policy is versioned and published in full. It changes in your account only when you re-run the refresh command from the dashboard.
          </p>
          <div className="flex flex-wrap gap-x-5 gap-y-2">
            <Ext href={LINKS.policyJson}>policy.json</Ext>
            <Ext href={LINKS.iamDoc}>IAM_POLICIES.md</Ext>
          </div>
        </div>
      </div>
    </section>
  );
}

const ROLE_DELETE_DOES = ['Stops every new AssumeRole call. Launchpad can no longer deploy, read logs or change anything.'];
const ROLE_DELETE_DOES_NOT = [
  'Remove what was built. The VPC, NAT gateway, load balancer, services and databases keep running, and keep billing.',
  'Remove IAM roles and policies created while the role existed, such as task execution roles.',
  'End sessions already issued. They last until they expire, up to 2 hours, unless you revoke active sessions in IAM.',
  'Remove the GitHub webhooks that point at Launchpad.',
];

function Leaving() {
  return (
    <section id="leaving" aria-labelledby="leave-title" className={cn(section, 'bg-surface-1')}>
      <div className={container}>
        <SectionHead id="leave-title" label="Leaving" title="What you walk away with">
          <p>Everything Launchpad built is an ordinary AWS resource in your account. Here is exactly what removing access does.</p>
        </SectionHead>

        <div className="sd-stagger mt-12 grid gap-4 lg:grid-cols-2">
          <div className="rounded-lg border border-border bg-card p-6">
            <h3 className="text-base font-medium text-foreground">Deleting the role</h3>
            <p className="mt-4 text-xs font-medium text-success">Does</p>
            <ul className="mt-1.5 space-y-1.5 text-sm text-muted-foreground">
              {ROLE_DELETE_DOES.map((t) => <li key={t}>{t}</li>)}
            </ul>
            <p className="mt-4 text-xs font-medium text-warning">Does not</p>
            <ul className="mt-1.5 list-disc space-y-1.5 pl-4 text-sm text-muted-foreground">
              {ROLE_DELETE_DOES_NOT.map((t) => <li key={t}>{t}</li>)}
            </ul>
            <div className="mt-5">
              <Ext href={LINKS.revokeDoc}>Revocation steps</Ext>
            </div>
          </div>

          <div className="grid gap-4">
            <div className="rounded-lg border border-border bg-card p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-base font-medium text-foreground">Exit export</h3>
                <ProofChips tags={['real']} />
              </div>
              <p className="mt-2 text-sm text-muted-foreground">
                A zip for the owner, built from Launchpad’s records without touching your account. It asks you to sign in again first.
              </p>
              <ul className="mt-3 grid gap-x-6 gap-y-1 font-mono text-xs text-foreground sm:grid-cols-2">
                <li>README.md: inventory</li>
                <li>REVOCATION.md</li>
                <li>terraform/main.tf + modules</li>
                <li>terraform/backend.hcl</li>
                <li>task-definition.json, secrets redacted</li>
                <li>build/env.example: CI seed</li>
              </ul>
            </div>
            <div className="rounded-lg border border-border bg-card p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-base font-medium text-foreground">Delete infrastructure</h3>
                <ProofChips tags={['simulated']} />
              </div>
              <p className="mt-2 text-sm text-muted-foreground">
                The owner can tear down everything Launchpad created. Afterwards it lists anything still tagged with the infrastructure’s
                launchpad:infra tag to confirm nothing is left. Databases are deleted without a final snapshot in this flow.
              </p>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}

function Features() {
  return (
    <section id="features" aria-labelledby="features-title" className={section}>
      <div className={container}>
        <SectionHead id="features-title" label="Features" title="What works today, and how we know">
          <p>
            Each feature says how it was proven. <span className="text-success">{PROOF_TAGS.real}</span> means it ran against a real AWS
            account. <span className="text-brand">{PROOF_TAGS.simulated}</span> means it ran end to end against mocked AWS.{' '}
            <span className="text-warning">{PROOF_TAGS.beta}</span> means it works but has known limits.
          </p>
        </SectionHead>
        <ul className="sd-stagger mt-12 grid gap-px overflow-hidden rounded-lg border border-border bg-border md:grid-cols-2 lg:grid-cols-3">
          {FEATURES.map((f, i) => (
            <li key={f.title} className="flex flex-col bg-background p-5" style={{ '--i': i % 3 } as React.CSSProperties}>
              <h3 className="text-sm font-medium text-foreground">{f.title}</h3>
              <p className="mt-1.5 flex-1 text-sm text-muted-foreground">{f.body}</p>
              <div className="mt-4 space-y-1.5">
                <ProofChips tags={f.proof} />
                {f.proofNote && <p className="text-xs text-muted-foreground">{f.proofNote}</p>}
              </div>
            </li>
          ))}
        </ul>
        <div className="sd mt-12 max-w-3xl">
          <ProductSketch />
        </div>
      </div>
    </section>
  );
}

function Roles() {
  return (
    <section id="roles" aria-labelledby="roles-title" className={cn(section, 'bg-surface-1')}>
      <div className={container}>
        <SectionHead id="roles-title" label="Organizations" title="Four roles, checked on the server">
          <p>Invite people by email. Only the owner can add or remove admins. There is no SSO, SAML, SCIM or MFA yet.</p>
        </SectionHead>
        <div className="sd mt-10">
          <RolesTable />
        </div>
      </div>
    </section>
  );
}

function Fit() {
  return (
    <section id="fit" aria-labelledby="fit-title" className={section}>
      <div className={container}>
        <SectionHead id="fit-title" label="Fit" title="Who it is for" />
        <div className="sd-stagger mt-10 grid gap-4 md:grid-cols-2">
          <div className="rounded-lg border border-border bg-card p-6">
            <h3 className="text-sm font-medium text-foreground">A good fit</h3>
            <ul className="mt-3 list-disc space-y-1.5 pl-4 text-sm text-muted-foreground">
              {FIT.for.map((t) => <li key={t}>{t}</li>)}
            </ul>
          </div>
          <div className="rounded-lg border border-border bg-card p-6">
            <h3 className="text-sm font-medium text-foreground">Not for you yet if</h3>
            <ul className="mt-3 list-disc space-y-1.5 pl-4 text-sm text-muted-foreground">
              {FIT.notYet.map((t) => <li key={t}>{t}</li>)}
            </ul>
          </div>
        </div>
      </div>
    </section>
  );
}

function Comparison() {
  return (
    <section id="compare" aria-labelledby="compare-title" className={cn(section, 'bg-surface-1')}>
      <div className={container}>
        <SectionHead id="compare-title" label="Compared" title="How it differs">
          <p>By category, not by vendor.</p>
        </SectionHead>
        <div className="relative mt-10 overflow-x-auto rounded-lg border border-border bg-card" tabIndex={0} role="region" aria-label="Comparison table">
          <table className="w-full min-w-[40rem] text-left text-sm">
            <thead className="bg-surface-1 text-xs text-muted-foreground">
              <tr>
                <td className="px-4 py-2.5" />
                {COMPARISON.columns.map((c, i) => (
                  <th key={c} scope="col" className={cn('px-4 py-2.5 font-medium', i === 2 && 'text-foreground')}>{c}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {COMPARISON.rows.map((r) => (
                <tr key={r.label}>
                  <th scope="row" className="px-4 py-3 font-medium text-foreground">{r.label}</th>
                  {r.cells.map((c, i) => (
                    <td key={i} className={cn('px-4 py-3 text-muted-foreground', i === 2 && 'text-foreground')}>{c}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}

function Faq() {
  return (
    <section id="faq" aria-labelledby="faq-title" className={section}>
      <div className={cn(container, 'grid gap-10 lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]')}>
        <SectionHead id="faq-title" label="FAQ" title="Questions a security review asks" />
        <div className="divide-y divide-border rounded-lg border border-border">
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
  );
}

function ClosingCta() {
  return (
    <section aria-labelledby="cta-title" className="border-t border-border bg-surface-1 py-20 sm:py-24">
      <div className={cn(container, 'flex flex-col items-start justify-between gap-6 sm:flex-row sm:items-center')}>
        <div>
          <h2 id="cta-title" className="text-2xl font-semibold tracking-tight sm:text-3xl">Start with a spare AWS account.</h2>
          <p className="mt-2 text-base text-muted-foreground">Read the script, read the policy, then decide.</p>
        </div>
        <div className="flex flex-wrap gap-3">
          <Link href="/login" className={buttonVariants({ size: 'lg' })}>
            Sign in with GitHub
            <ArrowRight className="size-4" aria-hidden="true" />
          </Link>
          <Link href="/security" className={buttonVariants({ variant: 'outline', size: 'lg' })}>
            Security details
          </Link>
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
        <StatusStrip />
        <HowItWorks />
        <WhatLivesWhere />
        <Permissions />
        <Leaving />
        <Features />
        {ORGS_ENABLED && <Roles />}
        <Fit />
        <Comparison />
        <Faq />
        <ClosingCta />
      </main>
      </ViewTransition>
      <SiteFooter />
    </div>
  );
}
