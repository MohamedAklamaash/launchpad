import type { Metadata } from 'next';
import { DocsShell } from '@/components/docs/docs-shell';
import { A, Section } from '@/components/docs/prose';

export const metadata: Metadata = {
  title: 'Troubleshooting',
  description: 'The errors you can hit while connecting an AWS account, provisioning, building in your account, deploying and adding custom domains, what causes them and how to fix them.',
  alternates: { canonical: '/docs/troubleshooting' },
};

type Issue = { message: string; fix: React.ReactNode };

function Issues({ items }: { items: Issue[] }) {
  return (
    <dl className="divide-y divide-border rounded-lg border border-border">
      {items.map((i) => (
        <div key={i.message} className="px-4 py-3.5">
          <dt className="break-words font-mono text-[0.8125rem] text-foreground">{i.message}</dt>
          <dd className="mt-1.5 text-sm text-muted-foreground">{i.fix}</dd>
        </div>
      ))}
    </dl>
  );
}

const B = ({ children }: { children: React.ReactNode }) => <strong className="text-foreground">{children}</strong>;

const SCRIPT: Issue[] = [
  { message: 'ERROR: the AWS CLI (\'aws\') was not found.', fix: 'Run the command in AWS CloudShell, which has the AWS CLI and curl already, or install the AWS CLI.' },
  { message: 'ERROR: could not read your AWS identity (\'aws sts get-caller-identity\' failed)', fix: 'Your shell is not signed in to AWS. Run aws sso login or aws configure, or use CloudShell.' },
  { message: 'ERROR: you are signed in to AWS account X but this infrastructure was created for account Y.', fix: 'Switch to the account you entered in the dashboard and run the same command again. Nothing was changed.' },
  { message: 'ERROR: <VARIABLE> is not set. Your pasted command looks cut off', fix: 'Copy the whole command again from the dashboard, including every export line.' },
  { message: 'ERROR: AWS rejected the step \'<step>\'', fix: 'Your AWS identity is missing one of the IAM permissions the script needs, or an organization SCP, a permissions boundary or an MFA requirement is blocking it. The message lists the permissions. Running as an administrator avoids this.' },
];

const CALLBACK: Issue[] = [
  { message: 'ERROR: Launchpad did not accept the onboarding callback (HTTP n). Your IAM role and policy are already in place; only the notification failed.', fix: 'The role exists. The line after this one says why Launchpad refused, and the fixes below cover each case. Re-running the command is safe.' },
  { message: 'Launchpad could not assume the role yet; IAM changes can take a moment to propagate.', fix: 'New IAM roles take a few seconds to become usable. Wait 30 seconds and run the same command again.' },
  { message: 'Onboarding token expired; open the infrastructure page and click Show setup command for a fresh token', fix: <>Tokens last 24 hours and work once. Choose <B>Show setup command</B> on the infrastructure page and run the new command.</> },
  { message: 'Onboarding token already used', fix: <>The account is probably connected already; check the infrastructure page. If it still waits for the script, get a fresh command with <B>Show setup command</B>.</> },
  { message: 'Infrastructure not found or account ID does not match', fix: 'The script ran in a different AWS account than the one entered in the dashboard. Run it in the right account.' },
  { message: 'Too many attempts, try again later', fix: 'Wait a few minutes before running the command again.' },
  { message: 'This infrastructure uses keyless trust. Copy the current Refresh command from the dashboard; the command you ran is older and installed the AssumeRole trust instead.', fix: 'You ran a saved copy of an older command. Copy the Refresh policy command from the infrastructure page again and run that.' },
  { message: 'This Launchpad deployment cannot use web_identity trust.', fix: 'The command asked for keyless trust, but this Launchpad deployment has no signing key set up. Copy the command from the dashboard again; it only offers modes the deployment supports.' },
];

const PROVISION: Issue[] = [
  { message: 'This infrastructure was created in demo mode and never existed in AWS.', fix: 'It was added while the deployment ran without real AWS. Delete it and add the account again.' },
  { message: 'Provisioning failed. Use Reprovision to retry.', fix: <>The infrastructure page and the failure email show the reason. Fix it in your account if needed, then choose <B>Reprovision</B>. Launchpad picks up resources from the previous run.</> },
  { message: 'Launchpad could not access your AWS account. Re-run the onboarding script to refresh the deployment role, then retry.', fix: 'The role or its policy was changed or removed. Run the Refresh policy command from the infrastructure page, then retry.' },
  { message: 'An AWS service limit was reached in your account.', fix: 'New accounts often hit the default quotas for VPCs, Elastic IPs or NAT gateways. Request a limit increase in the AWS Service Quotas console, then retry.' },
  { message: 'A networking conflict stopped the run, often an overlapping VPC or CIDR range', fix: 'Something already in the account conflicts with the network Launchpad creates. Remove the conflict or use another region, then retry.' },
  { message: 'AWS did not have capacity for the requested resources', fix: 'Retry later, or use another region.' },
];

const POLICY: Issue[] = [
  { message: 'IAM policy out of date', fix: 'Launchpad needs permissions your role doesn’t have yet. The owner runs the Refresh policy command from the infrastructure page.' },
  { message: 'Launchpad\'s IAM role in your AWS account is missing CloudWatch metrics (or Cost Explorer) permissions. Re-run the refresh policy script and try again.', fix: 'Same fix: run the Refresh policy command, then try again.' },
  { message: 'Custom domains need this infrastructure\'s HTTPS app URL in your account first.', fix: <>Custom domains hang off the CloudFront distribution, which needs IAM policy version 12. Run <B>Refresh policy</B> and wait for the update to finish. On EKS, custom domains aren’t available yet.</> },
];

const BUILD: Issue[] = [
  { message: 'This infrastructure has no build project in your AWS account yet.', fix: <>Builds run in a CodeBuild project in your account, which needs IAM policy version 11. Run <B>Refresh policy</B> from the infrastructure page; Launchpad adds the project, and the next deploy builds there.</> },
  { message: 'The build project for this infrastructure is missing from your AWS account, or Launchpad may not use it.', fix: <>The project was deleted or its permissions changed. Run <B>Refresh policy</B>, which puts it back, then deploy again.</> },
  { message: 'Your AWS account\'s CodeBuild concurrent-build limit is reached (new accounts can start at 0 or 1).', fix: 'Wait for running builds to finish, or request a higher “Concurrently running builds” quota for CodeBuild in the AWS Service Quotas console, then deploy again.' },
  { message: 'Image builds for <provider> infrastructures are not available yet.', fix: 'Google Cloud, Azure and Kubernetes (all Beta) build in your account only when the operator has turned their real path on. Otherwise their builds run, simulated, on demo deployments only.' },
  { message: 'Repository owner/repo not found or no access', fix: 'The repository URL is wrong, or the GitHub account of the person who created the app can’t read it. For an organization repository, that account needs access and the organization may need to approve Launchpad’s OAuth app.' },
  { message: 'Branch or commit \'x\' not found in owner/repo', fix: 'Check the branch name in the app’s settings.' },
  { message: 'dockerfile_path must name a file, not the build context directory', fix: 'The Dockerfile path should point at the file, for example services/api/Dockerfile, relative to the repository root.' },
  { message: 'Docker Hub rate limit exceeded.', fix: 'Docker Hub limits anonymous pulls. Use the same base images from the ECR Public Gallery, for example public.ecr.aws/docker/library/python:3.11-slim.' },
  { message: 'Build <id> timed out after N seconds', fix: 'Builds can run for 30 minutes by default. Make the build faster, for example by ordering Dockerfile steps so dependency installs come before copying source.' },
  { message: 'Build quota reached: 20 builds per hour for your account (or 40 for this organization)', fix: 'Wait for the time shown, then redeploy. The organization quota is shared by every member and by pushes.' },
  { message: 'Too many concurrent builds for this infrastructure (max 2)', fix: 'Wait for a running build to finish.' },
  { message: 'This Node.js project has no start script and no server file', fix: 'Builds without a Dockerfile need something to run. Add a "start" script to package.json that starts your server, or add a Dockerfile. A front-end with a build script (Vite, Create React App, Vue, Astro, Gatsby, Next static export) needs neither: Launchpad builds it and serves the output folder with nginx.' },
  { message: 'Launchpad found Python requirements but nothing that says how to start the app', fix: 'Add a Procfile with a line like web: gunicorn app:app --bind 0.0.0.0:$PORT, or add a Dockerfile. Flask, FastAPI and Django projects with gunicorn or uvicorn in requirements.txt and an app object in app.py, main.py or wsgi.py need no Procfile.' },
  { message: 'This project asks for Node.js X (or Python X), which the buildpack builder does not have', fix: 'The message lists the versions the builder has. Change engines.node, .nvmrc, .python-version or runtime.txt, or add a Dockerfile.' },
  { message: 'The project is in the <folder>/ folder, not at the repository root', fix: 'Set the build context to that folder in the application settings, then deploy again. The new-application wizard fills it in for you.' },
  { message: 'Launchpad cannot tell which folder the build writes', fix: 'A front-end whose output folder is computed or outside the project cannot be served. Use a plain folder name (for example dist) for the build output, or add a Dockerfile.' },
  { message: 'This looks like a PHP project, and the buildpack builder has no PHP support', fix: 'Add a Dockerfile, for example from the php:apache image. Poetry and Pipenv projects need a requirements.txt or a Dockerfile too.' },
  { message: 'No Dockerfile was found at <path>', fix: 'Add the Dockerfile to the repository, or fix the Dockerfile path in the application settings.' },
  { message: 'Other build failures', fix: 'The error shows the last lines of the build log, and the full log is on the app page (and in the /launchpad/build log group in your CloudWatch for 30 days). A missing Dockerfile or a failing RUN step shows up there.' },
];

const DEPLOY: Issue[] = [
  { message: 'ERROR: App not reachable on any port after 180s', fix: 'Your app did not start listening within 3 minutes. Check that it listens on the port in the app settings (Launchpad sets PORT), binds to 0.0.0.0 rather than 127.0.0.1, and does not crash on start. The runtime logs show why.' },
  { message: 'Target group … had no healthy targets', fix: <>The load balancer never saw a healthy task. Same checks as above. On ECS Fargate, the image also needs a shell and <code className="font-mono">nc</code> for the container health check; see the <A href="/docs/quickstart#deploy">Quickstart</A>.</> },
  { message: 'CPU quota exceeded. Available: N', fix: 'The apps in this account would use more CPU (or memory) than its ceiling. Lower the app’s size or raise the ceiling in infrastructure settings.' },
  { message: 'Infrastructure is not active. Current status: X', fix: 'Wait for provisioning to finish, or fix a failed run with Reprovision.' },
  { message: 'An application with this name already exists in this infrastructure.', fix: 'Pick another name.' },
];

const WEBHOOK: Issue[] = [
  { message: 'Invalid signature', fix: 'GitHub shows this under the webhook’s Recent Deliveries. The secret in GitHub doesn’t match. Generate a new secret on the app page and paste it into the GitHub webhook.' },
  { message: 'Pushes are received but nothing deploys', fix: 'Only pushes to the app’s branch deploy. After a rollback, auto-deploy is paused until you choose Resume auto-deploy on push.' },
];

const DOMAINS: Issue[] = [
  { message: '<hostname> is already an alternate domain name on another CloudFront distribution (in some AWS account).', fix: 'A CloudFront alternate name is unique across all of AWS. Remove the name from the other distribution (it may be one of yours), then verify again.' },
  { message: 'The domain stays Pending', fix: 'Verification needs both the ownership TXT record and the certificate to be issued. If Launchpad wrote the records to your Route53 zone, wait a few minutes; otherwise check that the records shown on the app page exist at your DNS provider.' },
  { message: 'The domain stays Disabling', fix: 'Removing a domain disables its CloudFront distribution and deletes it once the change has spread, which takes several minutes. Launchpad retries on its own.' },
];

const SIGN_IN: Issue[] = [
  { message: 'Too many failed sign-ins for this email. Try again in N minute(s).', fix: 'Ten wrong passwords in 15 minutes lock the email briefly. Wait, or use Forgot password.' },
  { message: 'This email is already linked to a different sign-in account, such as another GitHub or Google account.', fix: 'Sign in with the GitHub or Google account you used before.' },
  { message: 'This email already has an account.', fix: 'Sign in the way the message names, or with your email and password, then connect GitHub in Settings.' },
  { message: 'Sign-in took too long or was opened in another browser. Try again.', fix: 'Start GitHub sign-in again in the same browser.' },
  { message: 'Too Many Requests', fix: 'You hit Launchpad’s request rate limit. Wait for the time shown and try again.' },
];

const OPERATOR: Issue[] = [
  { message: 'Platform AWS is not configured on this Launchpad deployment yet, so AWS accounts cannot be connected and apps cannot be deployed. Nothing was created in your account.', fix: 'Your infrastructure still uses ExternalId trust, which needs AWS credentials on the Launchpad side, and this deployment has none. If the infrastructure page offers to switch to keyless trust, run its Refresh policy command. Nothing is wrong in your account.' },
  { message: 'Onboarding is misconfigured', fix: 'The dashboard was built without a pinned version of the onboarding script, so it won’t show a command.' },
  { message: 'Build service is temporarily unavailable', fix: 'This deployment still runs the legacy builder on Launchpad’s side, and it is not set up. Builds in your own account don’t show this.' },
  { message: 'Webhook URL is not configured on the server', fix: 'This deployment has no public URL set, so it can’t give GitHub a webhook address.' },
  { message: 'EKS support is not enabled on this platform.', fix: 'This deployment offers ECS Fargate only.' },
  { message: 'CloudFormation template hosting isn\'t configured on this deployment yet.', fix: 'Use the onboarding script instead.' },
];

export default function Troubleshooting() {
  return (
    <DocsShell
      current="/docs/troubleshooting"
      eyebrow="Troubleshooting"
      title="Fixing common errors"
      lead={<p>Most entries start with the message exactly as Launchpad shows it. Search this page for the first words of the error you see.</p>}
    >
      <Section id="onboarding-script" title="The onboarding script stops"><Issues items={SCRIPT} /></Section>
      <Section id="onboarding-callback" title="The script finishes but onboarding fails"><Issues items={CALLBACK} /></Section>
      <Section id="provisioning" title="Provisioning fails"><Issues items={PROVISION} /></Section>
      <Section id="policy" title="Access denied after onboarding"><Issues items={POLICY} /></Section>
      <Section id="builds" title="Build failures"><Issues items={BUILD} /></Section>
      <Section id="deploys" title="Deploy failures"><Issues items={DEPLOY} /></Section>
      <Section id="webhooks" title="Auto-deploy"><Issues items={WEBHOOK} /></Section>
      <Section id="domains" title="Custom domains"><Issues items={DOMAINS} /></Section>
      <Section id="sign-in" title="Signing in"><Issues items={SIGN_IN} /></Section>
      <Section id="platform" title="Errors only the Launchpad operator can fix">
        <p>These mean the Launchpad deployment you use is missing a setting. Nothing in your AWS account causes them; tell whoever runs it.</p>
        <Issues items={OPERATOR} />
      </Section>
      <Section id="help" title="Still stuck">
        <p>
          Open an issue on <A href="https://github.com/MohamedAklamaash/launchpad/issues/new">GitHub</A> with the error text, what you were doing,
          and your infrastructure’s status. Leave out tokens, secrets and account IDs.
        </p>
      </Section>
    </DocsShell>
  );
}
