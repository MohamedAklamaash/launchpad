import type { Metadata } from 'next';
import { DocsShell } from '@/components/docs/docs-shell';
import { A, Bullets, C, Section, Table } from '@/components/docs/prose';

export const metadata: Metadata = {
  title: 'Concepts',
  description: 'Bring your own cloud, infrastructures and environments, applications and deploys, organizations and roles, and IAM policy versions.',
  alternates: { canonical: '/docs/concepts' },
};

const WHERE: [string, string][] = [
  ['Your cloud account', 'On AWS: network (VPC, subnets, NAT gateway), load balancer, ECS or EKS cluster, ECR images, your running apps, databases you add, CloudTrail, Terraform state.'],
  ['Launchpad’s platform', 'The dashboard and API, image builds (Kaniko on Launchpad’s own Fargate), the platform DNS zone for app hostnames, deploy history and build logs.'],
];

export default function Concepts() {
  return (
    <DocsShell
      current="/docs/concepts"
      eyebrow="Concepts"
      title="How Launchpad is put together"
      lead={<p>The few ideas behind every screen in the dashboard.</p>}
    >
      <Section id="byoc" title="Bring your own cloud">
        <p>
          Your apps run in your own cloud account, not in Launchpad’s. Your cloud provider bills you directly, and the resources stay yours if you stop using
          Launchpad. Launchpad reaches into your account through one identity that you create with the onboarding script: on AWS the IAM
          role <C>LaunchpadDeploymentRole</C>, on Google Cloud a service account, on Azure a service principal scoped to one resource group.
          Google Cloud and Azure are in Preview, and on Google Cloud Launchpad holds no credential yet.
        </p>
        <Table caption="What runs where" head={['Where', 'What']} rows={WHERE} />
        <p>
          On AWS, only Launchpad’s platform IAM user can assume the role, and only with your infrastructure’s ExternalId. Each session lasts at most
          2 hours and is kept in memory, never stored. The role has administrator-level access because its policy grants <C>iam:*</C>, which
          is why we recommend a dedicated AWS account. <A href="/security">Security &amp; permissions</A> lists every permission.
        </p>
      </Section>

      <Section id="infrastructure" title="Infrastructures and environments">
        <p>
          An <strong className="text-foreground">infrastructure</strong> is one cloud account (an AWS account, GCP project or Azure subscription) in one region, with a compute target (serverless containers
          or a Kubernetes cluster) and CPU and memory ceilings. The <strong className="text-foreground">environment</strong> is what Launchpad provisions for it:
          the network, load balancer or ingress, cluster and registry (simulated on Google Cloud and Azure). Each infrastructure has exactly one environment, and Launchpad’s emails use the word
          environment for it, as in “Your environment is live”.
        </p>
        <p>
          To keep production and staging apart, add two infrastructures. They can be in the same AWS account; the onboarding script adds
          each one’s ExternalId to the same role’s trust policy.
        </p>
        <p>
          Environment status moves through Pending (waiting for the script), Provisioning, Active, and Updating when settings change. Error
          means a run failed; use <strong className="text-foreground">Reprovision</strong> to retry. Destroying and Destroyed follow a delete.
        </p>
      </Section>

      <Section id="applications" title="Applications and deploys">
        <p>
          An <strong className="text-foreground">application</strong> is one GitHub repository and branch, built from a Dockerfile and run in one
          infrastructure. Every deploy builds a new image, pushes it to ECR in your account and rolls it out. By default, builds are limited to 20 an hour
          per user and 2 at a time per infrastructure, and each build can run for up to 30 minutes.
        </p>
        <p>
          Every deploy is recorded with its commit. You can roll back to an earlier successful deploy; the dialog shows the image and
          environment variable changes before you confirm. Rolling back pauses auto-deploy on push until you resume it. On ECS Fargate you
          can also put an app to sleep, which scales it to zero, and wake it later.
        </p>
      </Section>

      <Section id="organizations" title="Organizations and roles">
        <p>
          Everything you create belongs to an organization. You start with a personal organization, and you can create team organizations
          and invite people to them by email. Each member has one role: owner, admin, developer or viewer. An organization has one owner;
          ownership of a team organization can be transferred. See <A href="/docs/roles">Roles and permissions</A>.
        </p>
      </Section>

      <Section id="policy-versions" title="IAM policy versions">
        <p>
          The role’s policy is versioned. When a new Launchpad feature needs a permission your role doesn’t have yet, the infrastructure
          page shows <strong className="text-foreground">IAM policy out of date</strong> with the version you have and the version required.
        </p>
        <Bullets>
          <li>The owner opens the <strong className="text-foreground">Refresh policy</strong> command on the infrastructure page and runs it in the account, the same way as the onboarding command.</li>
          <li>It updates the policy in place and reports the new version. Deploys and other actions that needed the permission work again.</li>
          <li>Until then, actions that need the new permission fail with an access-denied error. See <A href="/docs/troubleshooting#policy">Troubleshooting</A>.</li>
        </Bullets>
      </Section>

      <Section id="leaving" title="Leaving">
        <Bullets>
          <li><strong className="text-foreground">Delete infrastructure</strong> destroys everything Terraform created in your account. Delete its apps and databases first. The IAM role stays; remove it with the uninstall script.</li>
          <li><strong className="text-foreground">Exit export</strong> downloads an inventory, a Terraform bundle and your task definitions, with every environment value redacted. It changes nothing in your account.</li>
          <li><strong className="text-foreground">Complete exit</strong> removes Launchpad’s DNS records and stops Launchpad from deploying, while your AWS resources keep running.</li>
        </Bullets>
        <p>The full steps, including revoking access, are on <A href="/security#revoke">Security &amp; permissions</A>.</p>
      </Section>
    </DocsShell>
  );
}
