import type { Metadata } from 'next';
import { ViewTransition } from 'react';
import { ArrowUpRight } from 'lucide-react';
import { PolicyGroups, TrustPolicy } from '@/components/landing/blocks';
import { SiteFooter, SiteHeader, container } from '@/components/landing/site-chrome';
import { IAM_POLICY_SUMMARY } from '@/lib/iam-policy-summary';
import { LINKS, STATUS_AS_OF } from '@/lib/landing-content';
import { cn } from '@/lib/utils';

export const metadata: Metadata = {
  title: 'Security',
  description:
    'What Launchpad’s IAM role can do in your AWS account, what Launchpad stores, how credentials work, what we do not have yet, and how to report a vulnerability.',
};

const STORED = [
  ['Your AWS account id and region', 'To address the role and the resources.'],
  ['App configuration', 'Repository, branch, Dockerfile path, build context, CPU and memory.'],
  ['Member names and emails', 'For sign-in, organizations and invitations.'],
  ['Environment variables', 'Encrypted at rest with Fernet in Launchpad’s database.'],
  ['Your GitHub token', 'From GitHub sign-in, with repo scope. Stored unencrypted in Launchpad’s database today. This is a known gap.'],
  ['Deploy history and build logs', 'So you can roll back and read past builds.'],
];

const NOT_STORED = [
  'Long-lived keys to your account. Launchpad only ever holds temporary STS sessions for it.',
  'Database passwords. Terraform generates them into Secrets Manager in your account (they are also in the Terraform state there), and ECS tasks reference them by ARN. Launchpad has no code path that reads them back.',
  'Your source code after a build. The tarball is deleted from Launchpad’s bucket when the build ends.',
];

const MISSING = [
  'No SOC 2, ISO 27001, HIPAA or GDPR attestation or certification.',
  'No SSO, SAML or SCIM. No multi-factor authentication.',
  'No audit-log screen for customers.',
  'No status page and no SLA.',
];

const CREDENTIALS = [
  {
    title: 'Sessions into your account',
    body: 'Launchpad calls sts:AssumeRole with your ExternalId and gets a session that lasts up to 2 hours. Sessions are held in worker memory and are never written to a database or disk.',
  },
  {
    title: 'The platform IAM user',
    body: 'The principal in your trust policy is a Launchpad IAM user in Launchpad’s own AWS account. That user has long-lived access keys, held by the Launchpad backend. Anyone with those keys and your ExternalId could assume your role, which is why the trust policy names both.',
  },
  {
    title: 'Image pushes',
    body: 'The builder never sees the full session. It gets a separate 15-minute session from the same role, narrowed by a session policy to pushing into one ECR repository.',
  },
  {
    title: 'Onboarding token',
    body: 'Single-use, stored only as a SHA-256 hash, expires after 24 hours, and is burned by the onboarding callback.',
  },
  {
    title: 'GitHub webhooks',
    body: 'Each app has its own webhook secret. Every delivery is checked against X-Hub-Signature-256 with a constant-time comparison.',
  },
];

const SOURCE_FLOW = [
  'A push arrives on the app’s signed webhook.',
  'A Launchpad worker downloads the repository tarball from GitHub with your GitHub token.',
  'The tarball is uploaded to a per-build object in a Launchpad S3 bucket.',
  'Kaniko on Launchpad’s Fargate builds the image (30-minute limit).',
  'The image is pushed to ECR in your account with the narrowed 15-minute session.',
  'The tarball is deleted. Build logs stay in Launchpad’s account.',
];

const h2 = 'text-xl font-semibold tracking-tight text-foreground sm:text-2xl';

function Ext({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 font-medium text-brand underline-offset-4 hover:underline">
      {children}
      <ArrowUpRight className="size-3.5" aria-hidden="true" />
    </a>
  );
}

export default function SecurityPage() {
  return (
    <div className="landing min-h-dvh bg-background text-foreground">
      <SiteHeader />
      <ViewTransition>
      <main className={cn(container, 'py-14 sm:py-20')}>
        <header className="max-w-3xl">
          <p className="font-mono text-xs text-brand">Security · as of <time dateTime={STATUS_AS_OF}>{STATUS_AS_OF}</time></p>
          <h1 className="mt-2 text-3xl font-semibold tracking-tight sm:text-4xl">What Launchpad can do in your account</h1>
          <p className="mt-4 text-base text-muted-foreground">
            The short version: the role Launchpad uses is effectively an administrator of the AWS account it lives in, protected by a
            trust policy that names one Launchpad IAM user and your ExternalId. Use a dedicated AWS account.
          </p>
        </header>

        <section aria-labelledby="role" className="mt-16">
          <h2 id="role" className={h2}>The role and its policy (v{IAM_POLICY_SUMMARY.policyVersion})</h2>
          <p className="mt-3 max-w-3xl text-sm text-muted-foreground">
            This is every statement in {IAM_POLICY_SUMMARY.policyName}. The JSON in the repository is the source of truth; the script
            installs exactly that. It changes in your account only when you re-run the refresh command.
          </p>
          <div className="mt-6 grid gap-6">
            <TrustPolicy />
            <PolicyGroups />
          </div>
          <p className="mt-4 flex flex-wrap gap-x-5 gap-y-2 text-sm">
            <Ext href={LINKS.policyJson}>policy.json</Ext>
            <Ext href={LINKS.iamDoc}>IAM_POLICIES.md</Ext>
            <Ext href={LINKS.script}>create_aws_role.sh</Ext>
          </p>
        </section>

        <section aria-labelledby="stored" className="mt-16 grid gap-10 lg:grid-cols-2">
          <div>
            <h2 id="stored" className={h2}>What Launchpad stores</h2>
            <dl className="mt-5 divide-y divide-border rounded-lg border border-border">
              {STORED.map(([k, v]) => (
                <div key={k} className="px-5 py-3.5">
                  <dt className="text-sm font-medium text-foreground">{k}</dt>
                  <dd className="mt-0.5 text-sm text-muted-foreground">{v}</dd>
                </div>
              ))}
            </dl>
          </div>
          <div>
            <h2 className={h2}>What it does not store</h2>
            <ul className="mt-5 list-disc space-y-2 pl-5 text-sm text-muted-foreground">
              {NOT_STORED.map((t) => <li key={t}>{t}</li>)}
            </ul>
            <h2 className={cn(h2, 'mt-10')}>What we do not have</h2>
            <ul className="mt-5 list-disc space-y-2 pl-5 text-sm text-muted-foreground">
              {MISSING.map((t) => <li key={t}>{t}</li>)}
            </ul>
          </div>
        </section>

        <section aria-labelledby="creds" className="mt-16">
          <h2 id="creds" className={h2}>How credentials work</h2>
          <dl className="mt-5 grid gap-px overflow-hidden rounded-lg border border-border bg-border md:grid-cols-2">
            {CREDENTIALS.map((c) => (
              <div key={c.title} className="bg-background p-5">
                <dt className="text-sm font-medium text-foreground">{c.title}</dt>
                <dd className="mt-1 text-sm text-muted-foreground">{c.body}</dd>
              </div>
            ))}
          </dl>
        </section>

        <section aria-labelledby="source" className="mt-16 max-w-3xl">
          <h2 id="source" className={h2}>Where your source code goes</h2>
          <ol className="mt-5 list-decimal space-y-2 pl-5 text-sm text-muted-foreground">
            {SOURCE_FLOW.map((t) => <li key={t}>{t}</li>)}
          </ol>
        </section>

        <section aria-labelledby="revoke" className="mt-16 max-w-3xl">
          <h2 id="revoke" className={h2}>Revoking access</h2>
          <ol className="mt-5 list-decimal space-y-2 pl-5 text-sm text-muted-foreground">
            <li>Delete the infrastructure in the dashboard first, while Launchpad can still clean up what it built. In this flow databases are deleted without a final snapshot.</li>
            <li>Run the uninstall script, or delete the role and policy by hand in the order IAM requires.</li>
            <li>Sessions already issued stay valid until they expire, up to 2 hours. Use “Revoke active sessions” on the role in the IAM console to cut them off now.</li>
            <li>Remove the GitHub webhooks that point at Launchpad from each repository.</li>
          </ol>
          <p className="mt-4 flex flex-wrap gap-x-5 gap-y-2 text-sm">
            <Ext href={LINKS.revokeDoc}>Revocation steps</Ext>
            <Ext href={LINKS.uninstallScript}>delete_aws_role.sh</Ext>
          </p>
        </section>

        <section aria-labelledby="report" className="mt-16 max-w-3xl">
          <h2 id="report" className={h2}>Reporting a vulnerability</h2>
          <p className="mt-3 text-sm text-muted-foreground">
            Please do not post details in a public issue. Private reporting is not set up yet: open an issue titled “Security contact
            request” with no details, and the maintainer will arrange a private channel. SECURITY.md has the details.
          </p>
          <p className="mt-4 flex flex-wrap gap-x-5 gap-y-2 text-sm">
            <Ext href={LINKS.newIssue}>Open an issue</Ext>
            <Ext href={LINKS.securityPolicy}>SECURITY.md</Ext>
          </p>
        </section>
      </main>
      </ViewTransition>
      <SiteFooter />
    </div>
  );
}
