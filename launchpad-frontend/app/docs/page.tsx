import type { Metadata } from 'next';
import Link from 'next/link';
import { ArrowRight } from 'lucide-react';
import { DocsShell } from '@/components/docs/docs-shell';
import { A, Bullets, Section } from '@/components/docs/prose';
import { DOCS } from '@/lib/docs-nav';
import { CloudsStrip } from '@/components/landing/clouds-strip';
import { LINKS } from '@/lib/landing-content';
import { adapterFor, DEFAULT_PROVIDER } from '@/lib/providers';

export const metadata: Metadata = {
  title: 'Docs',
  description: `How to connect your cloud account to Launchpad, what runs there and what Launchpad holds, deploying from GitHub, who can do what, and fixing errors.`,
  alternates: { canonical: '/docs' },
};

export default function DocsHome() {
  const home = adapterFor(DEFAULT_PROVIDER);
  return (
    <DocsShell
      current="/docs"
      eyebrow="Documentation"
      title="Launchpad docs"
      lead={
        <p>
          Launchpad deploys apps from GitHub into your own cloud account. You connect the account once by running a script that creates one role for
          Launchpad there. Launchpad then sets up the network, load balancer, cluster, image builder and HTTPS URL in that account, and every push
          builds and deploys your app there. Launchpad itself is only the dashboard and API; see <A href="/docs/concepts#held">what it holds</A>.
        </p>
      }
    >
      <CloudsStrip className="mb-8" />
      <ul className="grid gap-3 sm:grid-cols-2">
        {DOCS.filter((d) => d.href !== '/docs').map((d) => (
          <li key={d.href}>
            <Link
              href={d.href}
              className="group flex h-full flex-col gap-1 rounded-lg border border-border p-4 transition-colors hover:border-hairline-strong hover:bg-surface-1"
            >
              <span className="flex items-center justify-between text-sm font-medium text-foreground">
                {d.title}
                <ArrowRight className="size-4 text-muted-foreground transition-transform group-hover:translate-x-0.5" aria-hidden="true" />
              </span>
              <span className="text-sm text-muted-foreground">{d.summary}</span>
            </Link>
          </li>
        ))}
      </ul>

      <Section id="before-you-start" title="Before you start">
        <Bullets>
          <li>Access to your {home.accountNoun} with administrator rights, or with the IAM permissions listed in the Quickstart. We recommend a dedicated account for Launchpad.</li>
          <li>A GitHub account, and a repository with a Dockerfile.</li>
          <li>About 15 minutes. Most of it is Launchpad provisioning your account while you wait.</li>
        </Bullets>
        <p>
          Launchpad itself is free right now. Your cloud provider bills you directly for what runs in your account. On {home.label} that starts with a NAT gateway and a load balancer as
          soon as an account is provisioned, then build minutes, containers and traffic as you deploy. See <A href="/docs/concepts#costs">what you pay for</A> and{' '}
          <A href="/pricing">Pricing</A>.
        </p>
      </Section>

      <Section id="more" title="More reference">
        <Bullets>
          <li><A href="/security">Security &amp; permissions</A>: every permission the role has, what Launchpad stores, and how to leave.</li>
          <li><A href={LINKS.iamDoc}>IAM policy guide</A>: manual setup, CloudFormation and revoking access.</li>
          <li><A href={LINKS.runtimeLogsDoc}>Runtime logs</A>: how app logs are read from CloudWatch.</li>
          <li><A href={LINKS.keylessDoc}>Keyless trust</A>: how the role trusts Launchpad’s signing key, and the threat model.</li>
          <li><A href={LINKS.cliDoc}>Command line</A> and <A href={LINKS.mcpDoc}>MCP server</A>: manage deploys with a personal API token (Settings, API tokens).</li>
          <li><A href={LINKS.appUrlsDoc}>App URLs and domains</A>: the CloudFront URL and custom domains in your account.</li>
          <li><A href={LINKS.repo}>Source on GitHub</A>, including the onboarding script you run.</li>
        </Bullets>
      </Section>
    </DocsShell>
  );
}
