import { ArrowUpRight } from 'lucide-react';
import { ArchitectureDiagram } from '@/components/landing/architecture-diagram';
import { BetaBadge, PolicyGroups, RolesTable, TrustPolicy } from '@/components/landing/blocks';
import { SectionHead, container } from '@/components/landing/site-chrome';
import { IAM_POLICY_SUMMARY } from '@/lib/iam-policy-summary';
import { COMPARISON, FAQ, FEATURES, FIT, LINKS } from '@/lib/landing-content';
import { cn } from '@/lib/utils';

const section = 'border-t border-border py-20 sm:py-24';
const extLink = 'inline-flex items-center gap-1 text-sm font-medium text-brand underline-offset-4 hover:underline';

export function Ext({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className={extLink}>
      {children}
      <ArrowUpRight className="size-3.5" aria-hidden="true" />
    </a>
  );
}

export function WhatLivesWhere() {
  return (
    <section id="architecture" aria-labelledby="arch-title" className={cn(section, 'bg-surface-1')}>
      <div className={container}>
        <SectionHead id="arch-title" label="What lives where" title="Your account holds the running system">
          <p>
            Apps, builds, images, URLs, databases, secrets, logs and Terraform state are in your AWS account. Launchpad keeps the dashboard and
            API, its own database and the key it signs tokens with. Your source passes through a Launchpad worker on its way from GitHub to the
            build bucket in your account.
          </p>
        </SectionHead>
        <div className="sd mt-12">
          <ArchitectureDiagram />
        </div>
      </div>
    </section>
  );
}

export function Permissions() {
  return (
    <section id="permissions" aria-labelledby="perm-title" className={section}>
      <div className={container}>
        <div className="grid gap-10 lg:grid-cols-[minmax(0,1fr)_minmax(0,22rem)] lg:items-end">
          <SectionHead id="perm-title" label={`Permissions · Policy v${IAM_POLICY_SUMMARY.policyVersion}`} title="What the role can do, in full">
            <p>
              The policy grants iam:*, so this role is effectively an administrator of the account it lives in. The only thing standing
              between it and anyone else is the trust policy: tokens signed by Launchpad’s OIDC issuer for your infrastructure id, or on older connections one Launchpad IAM user and an ExternalId.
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

const ROLE_DELETE_DOES = ['Stops every new session, keyless or ExternalId. Launchpad can no longer build, deploy, read logs or change anything.'];
const ROLE_DELETE_DOES_NOT = [
  'Remove what was built. The VPC, NAT gateway, load balancer, CloudFront distribution, build project, services and databases keep running, and keep billing.',
  'Delete the Launchpad OpenID Connect identity provider that a keyless connection registered. Remove it under IAM → Identity providers.',
  'Remove IAM roles and policies created while the role existed, such as task execution roles.',
  'End sessions already issued. They last until they expire, up to 2 hours, unless you revoke active sessions in IAM.',
  'Remove the GitHub webhooks that point at Launchpad.',
];

export function Leaving() {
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
              <h3 className="text-base font-medium text-foreground">Exit export</h3>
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
              <h3 className="text-base font-medium text-foreground">Complete exit</h3>
              <p className="mt-2 text-sm text-muted-foreground">
                Keeps everything running and makes it yours to operate: Launchpad stops deploying to the infrastructure and removes the custom
                domains it set up. The apps keep serving on their CloudFront URL.
              </p>
            </div>
            <div className="rounded-lg border border-border bg-card p-6">
              <h3 className="text-base font-medium text-foreground">Delete infrastructure</h3>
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

export function Features() {
  return (
    <section id="features" aria-labelledby="features-title" className={section}>
      <div className={container}>
        <SectionHead id="features-title" label="Features" title="Everything in the box">
          <p>
            Features marked <span className="text-warning">Beta</span> work today and have known limits we are still closing.
          </p>
        </SectionHead>
        <ul className="sd-stagger mt-12 grid gap-px overflow-hidden rounded-lg border border-border bg-border md:grid-cols-2 lg:grid-cols-3">
          {FEATURES.map((f, i) => (
            <li key={f.title} className="flex flex-col bg-background p-5" style={{ '--i': i % 3 } as React.CSSProperties}>
              <h3 className="flex flex-wrap items-center gap-2 text-sm font-medium text-foreground">
                {f.title}
                {f.beta && <BetaBadge />}
              </h3>
              <p className="mt-1.5 flex-1 text-sm text-muted-foreground">{f.body}</p>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

export function Roles() {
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

export function Fit() {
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

export function Comparison() {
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

export function Faq() {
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
