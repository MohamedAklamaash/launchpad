import type { Metadata } from 'next';
import { CodeBlock } from '@/components/landing/blocks';
import { DocsShell } from '@/components/docs/docs-shell';
import { A, Bullets, C, H3, Note, Section, Steps } from '@/components/docs/prose';
import { LINKS, ONBOARDING_COMMAND } from '@/lib/landing-content';

export const metadata: Metadata = {
  title: 'Quickstart',
  description: 'Sign in with GitHub, connect your AWS account with the onboarding command, deploy an app that builds and runs in your account, and turn on auto-deploy.',
  alternates: { canonical: '/docs/quickstart' },
};

const GCP_GUIDE = `${LINKS.repo}/blob/main/docs/ONBOARDING_GCP.md`;
const AZURE_GUIDE = `${LINKS.repo}/blob/main/docs/ONBOARDING_AZURE.md`;
const K8S_GUIDE = `${LINKS.repo}/blob/main/docs/ONBOARDING_KUBERNETES.md`;

const SCRIPT_PERMISSIONS =
  'sts:GetCallerIdentity, iam:GetRole, iam:CreateRole, iam:UpdateAssumeRolePolicy, iam:UpdateRole, iam:TagRole, iam:GetPolicy, iam:GetPolicyVersion, iam:ListPolicyVersions, iam:CreatePolicy, iam:CreatePolicyVersion, iam:DeletePolicyVersion, iam:AttachRolePolicy';

const KEYLESS_SCRIPT_PERMISSIONS =
  'iam:GetOpenIDConnectProvider, iam:CreateOpenIDConnectProvider, iam:AddClientIDToOpenIDConnectProvider, iam:TagOpenIDConnectProvider';

export default function Quickstart() {
  return (
    <DocsShell
      current="/docs/quickstart"
      eyebrow="Quickstart"
      title="From sign-in to your first deploy"
      lead={<p>Five steps: sign in, add your cloud account, run one command in it, deploy an app, and turn on deploys on push.</p>}
    >
      <Section id="sign-in" title="1. Sign in with GitHub">
        <p>
          Choose <strong className="text-foreground">Continue with GitHub</strong> on the sign-in page. Launchpad asks for the{' '}
          <C>repo</C>, <C>read:org</C> and <C>user:email</C> scopes. Your GitHub token is what Launchpad uses to download your repository
          for each build, which is how private repositories work. It is stored encrypted with AES-256-GCM.
        </p>
        <p>
          Email and password sign-in is for people who were invited to an organization by email. There is no open sign-up form for it.
        </p>
      </Section>

      <Section id="add-account" title="2. Add your cloud account">
        <p>In the dashboard, open <strong className="text-foreground">Infrastructure</strong> and choose <strong className="text-foreground">New infrastructure</strong>. The form has four steps:</p>
        <Steps>
          <li>
            <strong className="text-foreground">Provider</strong>: AWS, your own Kubernetes cluster, or in Beta Google Cloud or Azure. Beta means live and
            real-capable, not yet verified on a real account: the scripts are tested against stubbed cloud tools and their provisioning is
            mock-verified, and nothing has run in a real Google Cloud project or Azure subscription. Your own Kubernetes cluster is GA: agent mode
            has run end to end on a real cluster, direct mode is proven on a kind cluster in CI. Outside demo deployments a Beta provider, and your
            own cluster, show as not available until the operator turns their real path on.
          </li>
          <li><strong className="text-foreground">Account</strong>: a name, such as production or staging, and the 12-digit AWS account ID (or the GCP project ID or Azure subscription ID).</li>
          <li>
            <strong className="text-foreground">Compute</strong>: serverless containers or a Kubernetes cluster. On AWS that is ECS Fargate or EKS (if your
            Launchpad deployment has EKS enabled); on Google Cloud, Cloud Run or GKE Autopilot; on Azure, Container Apps or AKS. This can’t be
            changed later.
          </li>
          <li><strong className="text-foreground">Region</strong>: where Launchpad builds the network and cluster.</li>
        </Steps>
      </Section>

      <Section id="onboarding-command" title="3. Run the onboarding command in your account">
        <p>
          After you create the infrastructure, the dashboard shows a command and waits for it to connect. The rest of this step describes
          AWS. For Google Cloud and Azure, run the command in Google Cloud Shell or Azure Cloud Shell, and for Kubernetes wherever your kubectl reaches the cluster; the steps and exactly what each script
          grants are in <A href={GCP_GUIDE}>Connecting Google Cloud</A>, <A href={AZURE_GUIDE}>Connecting Azure</A> and{' '}
          <A href={K8S_GUIDE}>Connecting your Kubernetes cluster</A>.
        </p>
        <p>
          On AWS, run it in a shell signed in to that AWS account. AWS CloudShell is the easiest place, because it already has the AWS CLI and
          curl, which are the only two tools the script needs.
        </p>
        <CodeBlock title="Shape of the onboarding command (copy the real one from the dashboard)" code={ONBOARDING_COMMAND} />
        <Bullets>
          <li>
            It creates or updates one IAM role, <C>LaunchpadDeploymentRole</C>, and its policy, <C>LaunchpadDeploymentPolicy</C>. It is safe to run
            again.
          </li>
          <li>
            When the command sets <C>LAUNCHPAD_TRUST_MODE=web_identity</C> (keyless trust, the default on deployments that support it), it also
            registers Launchpad as an OpenID Connect identity provider in your account and lets the role trust it only for this infrastructure. No
            Launchpad AWS account appears in your trust policy. See <A href="/docs/concepts#trust">how Launchpad gets into your account</A>.
          </li>
          <li>
            The token in the command is single-use, valid for 24 hours and shown once. If it expires, open the infrastructure page and choose{' '}
            <strong className="text-foreground">Show setup command</strong> for a fresh one.
          </li>
          <li>
            The script stops before changing anything if you are signed in to a different AWS account than the one you entered.
          </li>
          <li>The script is pinned to a specific commit, and you can <A href={LINKS.script}>read it first</A>.</li>
        </Bullets>
        <Note title="Permissions the script needs">
          <p>An administrator has all of them. Otherwise you need: {SCRIPT_PERMISSIONS}. For keyless trust, also: {KEYLESS_SCRIPT_PERMISSIONS}. The script prints the full list if a step is refused.</p>
        </Note>
        <p>
          When the script finishes, Launchpad starts provisioning on its own. It takes about 5 to 10 minutes on ECS Fargate and 15 to 20 on
          EKS. The infrastructure page shows live progress, and you get an email when it is done. Everything it creates is in your account:
          a VPC with public and private subnets and one NAT gateway, an Application Load Balancer, an ECS cluster (or an EKS Auto Mode cluster),
          an ECR repository, a CodeBuild project with its source bucket and log group, a CloudFront distribution on ECS Fargate, and an S3 bucket
          and DynamoDB table for the Terraform state. The NAT gateway and the load balancer bill by the hour from here on; see{' '}
          <A href="/docs/concepts#costs">what you pay for</A>.
        </p>
      </Section>

      <Section id="deploy" title="4. Deploy an app">
        <p>Open <strong className="text-foreground">Applications</strong> and choose <strong className="text-foreground">Deploy application</strong>. Only accounts that have finished provisioning can be picked; with none, the screen leads you through connecting one and brings you back to the same repository.</p>
        <H3>What your repository needs</H3>
        <Bullets>
          <li>
            A Dockerfile. CodeBuild builds it in your account and pushes the image to your ECR repository; Launchpad only downloads the commit from
            GitHub and hands it to the build. See <A href="/docs/concepts#builds">the builder in your account</A>.
          </li>
          <li>
            A server listening on the port you enter, between 1 and 65535 (8080 by default; low ports such as 80 work on every target). Launchpad sets <C>PORT</C> to that value and{' '}
            <C>HOST</C> to <C>0.0.0.0</C>, unless you set <C>HOST</C> yourself.
          </li>
          <li>
            On ECS Fargate, a shell and <C>nc</C> in the image. The container health check runs <C>nc -z 127.0.0.1 &lt;port&gt;</C> inside your
            container, and fails without them. Alpine images have <C>nc</C> through BusyBox. Debian-based slim images need{' '}
            <C>apt-get install -y netcat-openbsd</C>. Distroless and scratch images can’t run the check.
          </li>
        </Bullets>
        <H3>The screen</H3>
        <p>
          Pick a repository from the list (the ones you used last come first) or paste its URL. Launchpad reads it and shows what it detected: how it
          builds (the Dockerfile, or buildpacks when there is none), the port, the account it runs on and the app name, taken from the repository.
          Press <strong className="text-foreground">Deploy</strong>. With one connected account nothing else is asked; with several, a compact picker names where it runs.
        </p>
        <p>The rest sits under <strong className="text-foreground">Advanced settings</strong>, closed until you want it:</p>
        <Bullets>
          <li><strong className="text-foreground">Branch</strong> (the repository’s default), <strong className="text-foreground">Dockerfile</strong> path and <strong className="text-foreground">Build context</strong>, relative to the repository root.</li>
          <li><strong className="text-foreground">Environment variables</strong>: paste a <C>.env</C> block or upload a file, up to 4 KB in total. Names listed in the repository’s <C>.env.example</C> appear as empty rows marked Needed. <C>PORT</C> and the <C>AWS_*</C> credential names are reserved. Values are encrypted at rest; secret-looking names are masked. Changing them later takes effect on the next deploy.</li>
          <li>The app name (lowercase letters, numbers and hyphens, unique within the account), the machine size on a Docker host target, a database to attach, and pull request previews where the platform offers them.</li>
        </Bullets>
        <p>
          You are not asked for CPU or memory. Serverless and Kubernetes targets size each app for you (0.25 vCPU and 0.5 GB to start). A Docker host VM target asks for a machine size instead.
        </p>
        <p>
          Creating the app starts the first deploy straight away. The progress list moves through Fetching source, Building, Pushing image and Rolling out to
          Live, and the build log streams on the app page from CodeBuild’s log in your account. Your app is then reachable at its URL:
        </p>
        <Bullets>
          <li>
            On ECS Fargate: <C>https://d&lt;id&gt;.cloudfront.net/&lt;app-name&gt;</C>, served by the CloudFront distribution in your account. An
            infrastructure on an IAM policy older than version 12 shows <C>http://&lt;load balancer&gt;/&lt;app-name&gt;</C> until its owner runs
            Refresh policy.
          </li>
          <li>On EKS: <C>http://&lt;load balancer&gt;/&lt;app-name&gt;</C>. EKS has no CloudFront URL yet.</li>
          <li>
            Either way, the <C>/&lt;app-name&gt;</C> prefix is removed before the request reaches your app, and passed along as{' '}
            <C>X-Forwarded-Prefix</C> and the <C>ROOT_PATH</C> variable so your app can build links.
          </li>
          <li>
            To serve the app on your own domain, open <strong className="text-foreground">Custom domains</strong> on the app page. See{' '}
            <A href="/docs/concepts#urls">App URLs and custom domains</A>.
          </li>
        </Bullets>
      </Section>

      <Section id="auto-deploy" title="5. Deploy on every push">
        <p>
          The deploy screen turns this on for you. Where the provider lets Launchpad add the webhook itself (GitLab and Bitbucket with a suitable token), nothing more is needed.
          For GitHub, the app page opens with the webhook URL and secret to paste, once. You can also do it by hand:
        </p>
        <Steps>
          <li>On the app page, under <strong className="text-foreground">Auto-deploy on push</strong>, choose <strong className="text-foreground">Generate webhook secret</strong>. Copy the URL and the secret; the secret is shown once.</li>
          <li>In GitHub, open the repository’s <strong className="text-foreground">Settings → Webhooks → Add webhook</strong>.</li>
          <li>Paste the URL and secret, set Content type to <C>application/json</C>, and choose <strong className="text-foreground">Just the push event</strong>.</li>
        </Steps>
        <p>
          GitHub sends a ping first, and the app page shows the latest delivery. Pushes to the app’s branch deploy. Pushes to other branches,
          and events other than push, are ignored. Every delivery is checked against its <C>X-Hub-Signature-256</C> signature.
        </p>
        <Note title="Rolling back pauses auto-deploy">
          <p>
            After a rollback, pushes are recorded but not deployed, so the next push doesn’t undo it. Choose{' '}
            <strong className="text-foreground">Resume auto-deploy on push</strong> when you are ready.
          </p>
        </Note>
      </Section>

      <Section id="next" title="Next">
        <Bullets>
          <li>Invite teammates from <strong className="text-foreground">Members</strong> and pick a role for each. See <A href="/docs/roles">Roles and permissions</A>.</li>
          <li>If something fails, the exact error text is on the app or infrastructure page. Look it up in <A href="/docs/troubleshooting">Troubleshooting</A>.</li>
        </Bullets>
      </Section>
    </DocsShell>
  );
}
