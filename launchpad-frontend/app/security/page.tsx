import type { Metadata } from 'next';
import { ViewTransition } from 'react';
import { ArrowUpRight } from 'lucide-react';
import {
  Comparison,
  Faq,
  Features,
  Fit,
  Leaving,
  Permissions,
  Roles,
  WhatLivesWhere,
} from '@/components/landing/detail-sections';
import { SiteFooter, SiteHeader, container } from '@/components/landing/site-chrome';
import { CloudPolicySections } from '@/components/landing/cloud-policy-sections';
import { LINKS } from '@/lib/landing-content';
import { ORGS_ENABLED } from '@/lib/orgs-enabled';
import { cn } from '@/lib/utils';

export const metadata: Metadata = {
  title: 'Security & permissions',
  alternates: { canonical: '/security' },
  description:
    'Every permission Launchpad has in your AWS account and what the Preview scripts grant, how keyless trust works, what lives in your account and what Launchpad stores, how to leave, and how to report a security issue.',
};

const STORED = [
  ['Your AWS account ID, GCP project ID or Azure subscription ID, and the region', 'To address the role, service account or service principal, and the resources.'],
  ['App configuration', 'Repository, branch, Dockerfile path, build context, CPU and memory.'],
  ['Member names and emails', 'For sign-in, organizations and invitations.'],
  ['Environment variables', 'Encrypted at rest with Fernet in Launchpad’s database.'],
  ['Azure client secret (Preview, older connections only)', 'Azure connections made before keyless trust (or on a deployment without it) use a client secret the script creates. It is encrypted at rest with AES-256-GCM and replaced every time you re-run the script. Keyless connections and connections through Launchpad’s app store no secret, and re-running the Refresh command switches an older connection to keyless and deletes the stored secret.'],
  ['Your GitHub token', 'From GitHub sign-in, with repo scope. Encrypted at rest with AES-256-GCM in Launchpad’s database and decrypted only to fetch your repository.'],
  ['Deploy history', 'Each deploy’s commit, image tag, status and a short error summary, so you can roll back. Build and app logs stay in CloudWatch in your account; the dashboard reads them when you open them.'],
  ['Custom domain records', 'The hostname, its certificate and distribution IDs, and exactly which DNS records Launchpad wrote, so it can remove those and nothing else.'],
];

const NOT_STORED = [
  'Long-lived keys to your cloud. On AWS Launchpad only ever holds temporary STS sessions. On Google Cloud (Preview) access is keyless through workload identity federation: no service account key exists and nothing is stored. On Azure (Preview) keyless connections and connections through Launchpad’s own app store nothing secret either. The one exception is the sealed client secret of older Azure connections listed above.',
  'Database passwords. Terraform generates them into Secrets Manager in your account (they are also in the Terraform state there), and ECS tasks reference them by ARN. Launchpad has no code path that reads them back.',
  'Your source code. A Launchpad worker downloads the commit and uploads it straight to the build bucket in your account, where it is deleted after the build.',
  'Your images. They are built and stored in your account; Launchpad never pulls or pushes them.',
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
    body: 'Where the deployment has an OIDC issuer, new connections are keyless. Launchpad signs a 5-minute token (aud sts.amazonaws.com, sub infra:<your infrastructure id>) with a key only its backend holds, sealed at rest, and calls sts:AssumeRoleWithWebIdentity. AWS STS checks the signature against the public keys at https://<dashboard host>/.well-known/jwks.json and against the conditions in your trust policy, then returns a session that lasts up to 2 hours. Sessions are held in worker memory and are never written to a database or disk. Older connections call sts:AssumeRole with your ExternalId instead.',
  },
  {
    title: 'Keyless trust: who can mint a token',
    body: 'Launchpad holds no AWS keys for a keyless connection. Whoever controls Launchpad’s signing key, or its domain (and so the published public keys), could mint tokens for every connected account. That is the same trust root as the dashboard itself. A captured token works for 5 minutes, for that one infrastructure only. Launchpad also refuses to use a role whose trust policy does not pin aud and sub exactly, so a loose trust policy cannot let another Launchpad customer in. This path is covered by unit and emulator tests and has not been verified against real AWS.',
  },
  {
    title: 'Google Cloud and Azure (Preview): keyless trust',
    body: 'The same issuer signs 5-minute tokens with sub infra:<your infrastructure id>. On Google Cloud your project gets a workload identity pool with one provider per infrastructure whose attribute condition accepts only that subject; Launchpad exchanges the token at Google’s Security Token Service and impersonates launchpad-deployer for a 1-hour token, and refuses a pool where any provider trusting it does not pin exactly one infrastructure. On Azure your app registration gets a federated identity credential for that exact subject and the audience api://AzureADTokenExchange. Terraform runs read fresh tokens from a loopback endpoint inside Launchpad’s worker instead of holding a long-lived one. These paths are tested against stubbed Google and Microsoft endpoints and have never run against a real Google Cloud project or Azure tenant: AWS is the only provider Launchpad has run on a real account.',
  },
  {
    title: 'The platform IAM user (older connections)',
    body: 'Infrastructures connected before keyless trust keep the old model until their owner re-runs the Refresh policy command from the dashboard. Their trust policy names a Launchpad IAM user in Launchpad’s own AWS account. That user has long-lived access keys, held by the Launchpad backend. Anyone with those keys and your ExternalId could assume your role, which is why that trust policy names both. Once Launchpad confirms it can assume the role through the issuer, the ExternalId trust is removed.',
  },
  {
    title: 'Builds',
    body: 'Builds run in a CodeBuild project in your account, under their own build role. That role can write to its own log group, read its own source bucket and push to your infrastructure’s ECR repository, nothing else. Launchpad starts and watches builds through your Launchpad role; it never holds the build role’s credentials.',
  },
  {
    title: 'Onboarding token',
    body: 'Single-use, stored only as a SHA-256 hash, expires after 24 hours, and is burned by the onboarding callback.',
  },
  {
    title: 'Azure (Preview): Launchpad’s app',
    body: 'One multi-tenant Microsoft Entra app, signing in with a certificate Launchpad holds (never stored in your tenant or in Launchpad’s database). A tenant admin grants consent through a single-use link tied to one infrastructure, and you give the app a custom role on one resource group. One certificate serves every tenant, so its compromise would reach every resource group that granted the app a role until it is rotated; the role you assign, and a tag on your resource group that only you can write, bound what it can do in yours. Never yet run against a real tenant.',
  },
  {
    title: 'GitHub webhooks',
    body: 'Each app has its own webhook secret. Every delivery is checked against X-Hub-Signature-256 with a constant-time comparison.',
  },
];

const SOURCE_FLOW = [
  'A push arrives on the app’s signed webhook.',
  'A Launchpad worker downloads the commit’s tarball from GitHub with your GitHub token.',
  'It uploads the tarball to the private build bucket in your account, through your Launchpad role.',
  'CodeBuild in your account builds the image (30-minute limit) and pushes it to your ECR repository.',
  'The tarball is deleted, and a lifecycle rule removes anything left after a day. Build logs stay in your CloudWatch for 30 days.',
];

const h2 = 'text-xl font-semibold text-foreground sm:text-2xl';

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
      <main>
        <header className={cn(container, 'py-14 sm:py-20')}>
          <div className="max-w-4xl">
          <p className="eyebrow">Security &amp; permissions</p>
          <h1 className="mt-2 text-3xl font-semibold sm:text-4xl">What Launchpad can do in your account</h1>
          <p className="mt-4 text-base text-muted-foreground">
            On AWS, Launchpad works through one IAM role in your account. That role has administrator-level access, because its policy grants
            iam:*. Only a token signed by Launchpad for your infrastructure can assume it (older connections: Launchpad’s platform IAM user, with your infrastructure’s ExternalId). We recommend a
            dedicated AWS account for Launchpad.
          </p>
          </div>
        </header>
        <Permissions />
        <section aria-label="Google Cloud and Azure permissions" className="border-t border-border py-16 sm:py-20">
          <div className={container}>
            <CloudPolicySections />
          </div>
        </section>
        <WhatLivesWhere />
        <section aria-label="Data and credentials" className="border-t border-border py-20 sm:py-24">
          <div className={container}>
        <section aria-labelledby="stored" className="grid gap-10 lg:grid-cols-2">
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
            <li>Delete the infrastructure in the dashboard first, while Launchpad can still clean up what it built. In this flow databases are deleted without a final snapshot. To keep your resources running instead, download the exit export and use Complete exit.</li>
            <li>Run the uninstall script, or delete the role and policy by hand in the order IAM requires.</li>
            <li>For a keyless connection, also delete the Launchpad identity provider under IAM → Identity providers, once no other role trusts it. The uninstall script leaves it in place.</li>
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
            There is no security email and no private advisory channel. Where a report goes depends on what it is about.
          </p>
          <dl className="mt-5 divide-y divide-border rounded-lg border border-border">
            <div className="px-5 py-4">
              <dt className="text-sm font-medium text-foreground">Something in your organization</dt>
              <dd className="mt-1 text-sm text-muted-foreground">
                Who has access, members and roles, an invitation you did not expect, a member account you think is compromised: tell
                your organization’s owner. That is the person who created the organization, or whoever ownership was later transferred
                to. Members can see who it is under Settings → Organization. The owner can remove members, change roles and revoke
                invitations (admins can too, for developers and viewers). Nobody at Launchpad handles these reports for you.
              </dd>
            </div>
            <div className="px-5 py-4">
              <dt className="text-sm font-medium text-foreground">A bug in Launchpad itself</dt>
              <dd className="mt-1 text-sm text-muted-foreground">
                A flaw in the platform, the onboarding script or the IAM policy is not something an organization owner can fix, and
                there is no dedicated platform security channel yet. Open a GitHub issue titled “Security contact request” with no
                details, and the maintainer will arrange a private way to receive them. Please do not post details publicly.
              </dd>
            </div>
          </dl>
          <p className="mt-4 flex flex-wrap gap-x-5 gap-y-2 text-sm">
            <Ext href={LINKS.newIssue}>Open an issue</Ext>
            <Ext href={LINKS.securityPolicy}>SECURITY.md</Ext>
          </p>
        </section>
          </div>
        </section>
        <Leaving />
        <Features />
        {ORGS_ENABLED && <Roles />}
        <Fit />
        <Comparison />
        <Faq />
      </main>
      </ViewTransition>
      <SiteFooter />
    </div>
  );
}
