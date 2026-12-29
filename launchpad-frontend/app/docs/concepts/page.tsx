import type { Metadata } from 'next';
import { DocsShell } from '@/components/docs/docs-shell';
import { A, Bullets, C, Note, Section, Table } from '@/components/docs/prose';

export const metadata: Metadata = {
  title: 'Concepts',
  description:
    'Everything runs in your cloud account: what Launchpad itself holds, keyless trust, the builder in your account, CloudFront URLs and custom domains, what you pay your cloud for, and how to leave.',
  alternates: { canonical: '/docs/concepts' },
};

const WHERE: [string, string][] = [
  [
    'Your cloud account',
    'On AWS: the network (VPC, subnets, one NAT gateway), the load balancer, the ECS or EKS cluster, the CodeBuild project that builds your images, the ECR registry they land in, the CloudFront URL in front of your apps, certificates and DNS records for custom domains, databases you add, your app and build logs in CloudWatch, and the Terraform state (an S3 bucket and a DynamoDB lock table).',
  ],
  [
    'Launchpad',
    'The dashboard and API. It stores what it needs to drive your account, listed below, and runs no app, build, registry, DNS zone or CDN of its own.',
  ],
];

const HELD: [string, string][] = [
  ['Your infrastructures', 'Name, cloud account ID, region, compute target, CPU and memory ceilings, which IAM policy version your role reports, and how the role trusts Launchpad.'],
  ['Your apps and deploys', 'Repository, branch, Dockerfile path, port and size; every deploy with its commit, image tag, status and a short error summary when it fails.'],
  ['Environment variables', 'Encrypted with Fernet in Launchpad’s database and written into your task definition (or Kubernetes Secret) at deploy time.'],
  ['Your GitHub token', 'From sign-in, sealed with AES-256-GCM. Launchpad uses it to download the commit it builds.'],
  ['Webhook secrets', 'One per app, used to check the signature on every push GitHub sends.'],
  ['Credentials for your account', 'None that last. On AWS Launchpad holds temporary role sessions of at most 2 hours, in memory only. Two cases are different: an older Azure connection (Beta) holds one client secret, and a bring-your-own Kubernetes cluster connected in direct mode holds a namespace-scoped ServiceAccount token, both sealed with AES-256-GCM. In agent mode Launchpad holds no cluster token at all.'],
];

export default function Concepts() {
  return (
    <DocsShell
      current="/docs/concepts"
      eyebrow="Concepts"
      title="How Launchpad is put together"
      lead={<p>The ideas behind every screen in the dashboard, and exactly where each piece runs.</p>}
    >
      <Section id="byoc" title="Everything runs in your account">
        <p>
          Your apps, their images, their builds and their URLs live in your own cloud account, so your cloud provider bills you directly and the resources stay
          yours if you stop using Launchpad. Launchpad itself is only the dashboard and the API behind it. It reaches into your account through one identity that
          you create with the onboarding script: on AWS the IAM role <C>LaunchpadDeploymentRole</C>.
        </p>
        <Table caption="What runs where" head={['Where', 'What']} rows={WHERE} />
        <p>
          Google Cloud and Azure are in Beta: live and real-capable, not yet verified on a real account. They are simulated end to end on
          demo deployments and have never been run against a real cloud account. AWS and bring-your-own Kubernetes are GA: the Kubernetes
          agent mode has run end to end on a real cluster, and direct mode is proven on a kind cluster in CI. Real clusters are turned on
          per deployment by the operator.
        </p>
      </Section>

      <Section id="held" title="What Launchpad itself holds">
        <Table caption="What Launchpad stores" head={['What', 'Detail']} rows={HELD} />
        <p>
          Build and app logs are not copied: the dashboard reads them from CloudWatch in your account when you open them. If Launchpad goes down, your apps keep
          running as ordinary services in your account; deploys, rollbacks and the dashboard wait until it is back.
        </p>
      </Section>

      <Section id="trust" title="How Launchpad gets into your account">
        <p>
          Launchpad has no AWS keys for your account. Each time it needs to act, it asks AWS STS for a short role session, and your role’s trust policy decides
          whether STS hands one over. There are two ways that trust can work, and the infrastructure page shows which one yours uses.
        </p>
        <p>
          <strong className="text-foreground">Keyless (OpenID Connect).</strong> Launchpad publishes a public signing key at its own address, the way a sign-in
          provider does. The script registers Launchpad as an identity provider in your account and lets the role accept a token only when it is meant for AWS
          (<C>aud</C> = <C>sts.amazonaws.com</C>) and names your infrastructure (<C>sub</C> = <C>infra:&lt;infrastructure id&gt;</C>). Launchpad signs a
          5-minute token, and STS checks the signature against the published key before it returns a session. No AWS account of Launchpad’s is involved.
          Before using a session, Launchpad also reads your role’s trust policy and refuses it unless both conditions are pinned with <C>StringEquals</C>, so
          a role that trusted every Launchpad token would not be used.
        </p>
        <p>
          <strong className="text-foreground">ExternalId.</strong> The older mode: one Launchpad IAM user may assume the role, and only with your
          infrastructure’s ID as the ExternalId.
        </p>
        <p>
          New AWS infrastructures use keyless trust whenever the Launchpad deployment has its signing key set up. Infrastructures connected earlier keep
          ExternalId until their owner runs the <strong className="text-foreground">Refresh policy</strong> command, and Launchpad switches only after it has
          assumed the role the new way. The signing key and Launchpad’s domain are what keyless trust rests on: whoever controlled both could mint tokens.
        </p>
        <Note title="Not yet proven on real AWS">
          <p>
            Keyless trust is covered by unit tests, stubbed-CLI script tests and a local AWS emulator, and the emulator does not check signatures. It has not yet
            run against a real AWS account.
          </p>
        </Note>
        <p>
          Either way the role is powerful. Its policy grants <C>iam:*</C> and other account-wide actions, so a dedicated AWS account for Launchpad is what we
          recommend. <A href="/security">Security &amp; permissions</A> lists every permission.
        </p>
      </Section>

      <Section id="builds" title="The builder in your account">
        <p>
          On AWS each infrastructure gets its own CodeBuild project, created by Launchpad’s Terraform alongside a private source bucket, a build log group and a
          build role that can push only to your infrastructure’s ECR repository. For each deploy Launchpad downloads the commit from GitHub, puts the source in
          that bucket and starts the build. CodeBuild builds your Dockerfile and pushes the image to ECR; on AWS with policy version 11 or later, nothing is built on Launchpad’s side.
        </p>
        <Bullets>
          <li>Builds run on a general-purpose medium Linux instance, time out after 30 minutes and keep their logs for 30 days in your CloudWatch.</li>
          <li>The source tarball is deleted after each build, and anything left behind expires after a day.</li>
          <li>
            The build project needs IAM policy version 11. An infrastructure on an older policy can’t build until its owner runs{' '}
            <strong className="text-foreground">Refresh policy</strong>; Launchpad then adds the project.
          </li>
          <li>New AWS accounts sometimes start with a CodeBuild concurrency quota of 0 or 1. The error says so and names the quota to raise.</li>
          <li>Google Cloud, Azure and bring-your-own Kubernetes have no builder in your account yet. On demo deployments their builds are simulated.</li>
        </Bullets>
      </Section>

      <Section id="urls" title="App URLs and custom domains">
        <p>
          On ECS Fargate, every app gets an HTTPS address from a CloudFront distribution in your account:{' '}
          <C>https://d&lt;id&gt;.cloudfront.net/&lt;app-name&gt;</C>. CloudFront’s own certificate covers it, so no domain is needed. The load balancer
          accepts traffic only from CloudFront, and only with a secret header that your distribution adds. The hop from CloudFront to the load balancer is
          plain HTTP inside AWS, because no certificate can be issued for a load balancer’s AWS name.
        </p>
        <p>
          The CloudFront URL needs IAM policy version 12. Until the owner runs <strong className="text-foreground">Refresh policy</strong>, an older
          infrastructure keeps its plain <C>http://&lt;load balancer&gt;/&lt;app-name&gt;</C> URL. EKS has no CloudFront URL yet and serves apps from its load
          balancer.
        </p>
        <p>
          A <strong className="text-foreground">custom domain</strong> gets an ACM certificate in your account (in us-east-1, which CloudFront requires) and its
          own CloudFront distribution. If a public Route53 hosted zone in your account covers the name, Launchpad writes the validation and routing records
          there; it may only touch CNAME, TXT, A and AAAA records, and only for the names it needs. Otherwise the dashboard shows the records for you to add at
          your DNS provider.
        </p>
      </Section>

      <Section id="costs" title="What you pay your cloud provider for">
        <p>
          Launchpad is free right now. Your cloud bill is not, and some of it starts as soon as an infrastructure is provisioned, before anything is deployed.
          On AWS:
        </p>
        <Bullets>
          <li><strong className="text-foreground">From provisioning on:</strong> the NAT gateway and its Elastic IP (hourly, plus per GB through it) and the Application Load Balancer. On EKS, the cluster control plane as well.</li>
          <li><strong className="text-foreground">Per app:</strong> Fargate tasks (or EKS Auto Mode nodes) for the default app size (0.25 vCPU, 0.5 GB), and CloudFront requests and data out.</li>
          <li><strong className="text-foreground">Per deploy:</strong> CodeBuild build minutes, and ECR storage for images (Launchpad keeps the last 10 per repository).</li>
          <li>
            <strong className="text-foreground">Logs:</strong> CloudWatch ingestion and storage. Build logs expire after 30 days; app log groups have no
            expiry, so set one in CloudWatch if you want them trimmed.
          </li>
          <li><strong className="text-foreground">Small:</strong> the Terraform state bucket and lock table, certificates (ACM public certificates are free) and DNS queries if you use a Route53 zone.</li>
          <li><strong className="text-foreground">If you add them:</strong> RDS, ElastiCache and DocumentDB databases.</li>
        </Bullets>
        <p>
          Check current rates on your provider’s pricing pages. The per-app cost view on the dashboard reads Cost Explorer once the cost-allocation tags are
          active. Deleting an infrastructure tears these resources down so they stop billing.
        </p>
      </Section>

      <Section id="infrastructure" title="Infrastructures and environments">
        <p>
          An <strong className="text-foreground">infrastructure</strong> is one cloud account (an AWS account, a Kubernetes cluster you bring, or in Beta a GCP
          project or Azure subscription) in one region, with a compute target and CPU and memory ceilings. The{' '}
          <strong className="text-foreground">environment</strong> is what Launchpad provisions for it: the network, load balancer, cluster, registry,
          builder and CloudFront URL. Each infrastructure has exactly one environment, and Launchpad’s emails use the word environment for it, as in “Your
          environment is live”.
        </p>
        <p>
          To keep production and staging apart, add two infrastructures. They can be in the same AWS account; the onboarding script adds each one to the same
          role’s trust policy.
        </p>
        <p>
          Environment status moves through Pending (waiting for the script), Provisioning, Active, and Updating when settings change. Error means a run failed;
          use <strong className="text-foreground">Reprovision</strong> to retry. Destroying and Destroyed follow a delete.
        </p>
      </Section>

      <Section id="applications" title="Applications and deploys">
        <p>
          An <strong className="text-foreground">application</strong> is one GitHub repository and branch, built from a Dockerfile and run in one
          infrastructure. Every deploy builds a new image in your account, pushes it to your registry and rolls it out. By default, builds are limited to 20 an
          hour per user, 40 an hour per organization and 2 at a time per infrastructure.
        </p>
        <p>
          Every deploy is recorded with its commit. You can roll back to an earlier successful deploy; the dialog shows the image and environment variable
          changes before you confirm. Rolling back pauses auto-deploy on push until you resume it. On ECS Fargate you can also put an app to sleep, which
          scales it to zero, and wake it later.
        </p>
      </Section>

      <Section id="organizations" title="Organizations and roles">
        <p>
          Everything you create belongs to an organization. You start with a personal organization, and you can create team organizations and invite people to
          them by email. Each member has one role: owner, admin, developer or viewer. An organization has one owner; ownership of a team organization can be
          transferred. See <A href="/docs/roles">Roles and permissions</A>.
        </p>
      </Section>

      <Section id="policy-versions" title="IAM policy versions">
        <p>
          The role’s policy is versioned. When a Launchpad feature needs a permission your role doesn’t have yet (the builder needed version 11, the CloudFront
          URL version 12), the infrastructure page shows <strong className="text-foreground">IAM policy out of date</strong> with the version you have and the
          version required.
        </p>
        <Bullets>
          <li>The owner opens the <strong className="text-foreground">Refresh policy</strong> command on the infrastructure page and runs it in the account, the same way as the onboarding command.</li>
          <li>It updates the policy in place and reports the new version. Launchpad then updates the environment, adding whatever the new version allows.</li>
          <li>Until then, actions that need the new permission fail with a message that says to refresh. See <A href="/docs/troubleshooting#policy">Troubleshooting</A>.</li>
        </Bullets>
      </Section>

      <Section id="leaving" title="Disconnecting and leaving">
        <p>Everything Launchpad built is in your account, so leaving is a matter of choosing how much of it to keep.</p>
        <Bullets>
          <li>
            <strong className="text-foreground">Exit export</strong> downloads an inventory of your resources, the Terraform that built them and your task
            definitions, with every environment value redacted. It changes nothing in your account.
          </li>
          <li>
            <strong className="text-foreground">Complete exit</strong> stops Launchpad from deploying to the infrastructure and removes your custom domains (the
            records it wrote, their certificates and distributions). Your network, cluster, apps and CloudFront URL keep running and billing, now yours to run.
          </li>
          <li>
            <strong className="text-foreground">Delete infrastructure</strong> destroys everything Terraform created, so it stops billing. Delete its apps and
            databases first.
          </li>
          <li>
            Last, remove Launchpad’s access: run the uninstall script, or delete <C>LaunchpadDeploymentRole</C> and its policy yourself. A keyless
            infrastructure also leaves the Launchpad identity provider under IAM → Identity providers; delete it once no other role trusts it.
          </li>
        </Bullets>
        <p>The full steps are on <A href="/security#revoke">Security &amp; permissions</A>.</p>
      </Section>
    </DocsShell>
  );
}
