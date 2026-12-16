# Local AWS emulator (Floci)

Runs the real `MODE=prod` code paths (onboarding script, STS AssumeRole with ExternalId,
Terraform provisioning, ECS deploys, managed databases, destroy) against
[Floci](https://github.com/floci-io/floci) (MIT, free, no account or token) instead of AWS.
Use it on a throwaway test host. Keep `DEPLOY_ENV=demo` there (`gen-env.py --dummy` writes it):
with `DEPLOY_ENV=production` the services refuse to start with `AWS_ENDPOINT_URL` set, and `floci/bootstrap-platform.sh` stops early. It sits between `MODE=dev` (every AWS call mocked) and
real AWS.

Last verified 2026-12-10 with Floci `2.6.0`, the AWS CLI `2.42.3`, Terraform `1.7.0` and the
`hashicorp/aws` provider `5.100.0`.

## How the app reaches the emulator

- **boto3** reads `AWS_ENDPOINT_URL` from the environment on its own (boto3 >= 1.28; the repo pins 1.42), so
  every client in both Django services follows it with no code change, and picks path-style
  S3 for `http://floci:4566` by itself.
- **Terraform** runs with a scrubbed environment (`TerraformWorker._exec_tf`), so the worker
  forwards `AWS_ENDPOINT_URL` (from `settings.AWS_ENDPOINT_URL`) only when it is set. It also
  runs `terraform init -backend-config=use_path_style=true` and writes
  `launchpad_endpoint_override.tf` with `s3_use_path_style = true`. With the variable unset,
  `main.tf`, the init command and the env are unchanged.
- Explicit endpoints are not redirected: the EKS token signer (`shared/k8s/token.py`) and the
  ECR registry host the legacy platform builder writes (`aws/platform_builder_credentials.py`).

## Recipe

Everything runs from `deploy/ec2` on the test host. Nothing publishes a port except Floci on
`127.0.0.1:4566`: the host Docker daemon pulls ECS task images from Floci's ECR through it.

```bash
python3 gen-env.py --dummy                  # platform principal: arn:aws:iam::123456789012:user/launchpad-platform; .env DEPLOY_ENV=demo
docker compose -f floci/docker-compose.floci.yml up -d --wait
floci/bootstrap-platform.sh ./env           # creates that IAM user in Floci; MODE=prod + AWS_ENDPOINT_URL in application/infrastructure.env
C="docker compose -p lpfloci-app -f docker-compose.prod.yml -f floci/docker-compose.app-overlay.yml"
$C up -d --wait postgres redis rabbitmq
$C exec -T postgres bash /opt/launchpad/postgres-roles.sh
$C exec -T rabbitmq sh /opt/launchpad/rabbitmq-init.sh
$C up -d --wait gateway application-service application-worker infrastructure-service infrastructure-worker
```

Floci picks the account from a 12-digit access key id. The customer is account
`222222222222`: its key acts as account root, as `aws configure` would in a fresh account.
Create the infrastructure with `code` `222222222222`, then run the onboarding script as that
customer:

```bash
docker run --rm --network container:<forwarder> \
  -e AWS_ENDPOINT_URL=http://floci:4566 -e AWS_ACCESS_KEY_ID=222222222222 -e AWS_SECRET_ACCESS_KEY=x \
  -e LAUNCHPAD_INFRA_ID -e LAUNCHPAD_ONBOARDING_TOKEN -e LAUNCHPAD_EXTERNAL_ID -e LAUNCHPAD_EXPECTED_ACCOUNT_ID \
  -e LAUNCHPAD_COMPUTE_TYPE -e LAUNCHPAD_PLATFORM_ACCOUNT_ID -e LAUNCHPAD_PLATFORM_USER \
  -e LAUNCHPAD_CALLBACK_URL=http://localhost:8000/api/infrastructures/onboarding/callback \
  -v "$PWD/../../app_scripts/create_aws_role.sh:/s.sh:ro" --entrypoint bash amazon/aws-cli:2.42.3 /s.sh
```

The script accepts only `https://` or `localhost` callbacks, so `<forwarder>` is a container
on both `lpfloci-net` and `lpfloci-app_internal` running
`alpine/socat TCP-LISTEN:8000,fork,reuseaddr TCP:gateway:8000`.

To get a token without auth-service, seed the `User`, `Organization` (id
`personal_org_id(user_id)`) and owner `Membership` rows in both Django services. Then sign
`{sub, account_id, org_id}` with `JWT_SECRET` (HS256), as in the local E2E harness.

## What was exercised

| Step | Result |
|---|---|
| Role, trust policy (ExternalId) and policy v9 created by `create_aws_role.sh` with real CLI calls | pass |
| Callback: AssumeRole with ExternalId, token burn, provision enqueued | pass |
| Wrong or missing ExternalId; another user in the platform account; another account's root | denied |
| Replayed or garbage onboarding token | 403 |
| State bucket and lock table, then Terraform vpc, iam, ecs, alb, ecr under the assumed role | pass, about 2 min |
| Floci restart with persistent storage, then reprovision | pass |
| ECS deploy: task definition pinned by digest, target group, listener rule, app SG, service stable, target healthy | pass |
| Request through the ALB proxy, the nginx sidecar and the app | HTTP 200 |
| Runtime logs API (CloudWatch Logs) | pass |
| Rollback | pass, with the ECR repo-name shim below |
| Managed Postgres: Terraform RDS module, secret, login with the secret's credentials | pass |
| Database delete, app delete, infrastructure destroy | pass |

## Emulator gaps

- **In-account builds run only as far as the CodeBuild API.** Floci 2.6.0 serves the
  CodeBuild control plane: `infra/aws/modules/build` applies (bucket, log group, role,
  project) and re-applies with no diff, and `StartBuild`/`BatchGetBuilds`/`StopBuild`
  answer. Its builds differ from AWS's: ids are `<project>:<n>` rather than a UUID, the
  reported log stream is `<yyyy/mm/dd>/<project>/<n>` rather than `build/<uuid>`, and without
  the Docker socket a build goes straight to `FAULT` (not tried with the socket: the CodeBuild
  image is several GB, too big for the test host's disk). The adapter reads the stream from
  `BatchGetBuilds` rather than deriving it, so both shapes work. To test the rest of a deploy,
  push an image into the infra's ECR repo at
  `localhost:4566/<account>/<region>/<repo>:<slug>-<sha>`, with a private `DOCKER_CONFIG`.
  Then call `deploy_application` with `_enforce_build_budgets`, `_start_platform_build` and
  `_wait_for_platform_build` stubbed to return that sha and digest.
- **ECR URIs are path-style** (`localhost:4566/<acct>/<region>/<repo>`).
  `ECRClient.repository_name_from_url` expects `<host>/<repo>`, so it returns
  `<acct>/<region>/<repo>`: lifecycle policies log a warning, and rollback's
  image-exists check fails with `RepositoryNotFound`. Floci's hostname-style URIs
  (`*.dkr.ecr.<region>.localhost:4566`) parse correctly, but the daemon refuses plain HTTP to
  them without `insecure-registries`, and Floci does not rewrite them for ECS pulls.
- **ACM**: Floci's DNS validation record lacks the middle label AWS uses
  (`_<hex>.acm-validations.aws.`), and `cert_bootstrap`'s shape check rejects it. Provisioning
  still succeeds; the HTTPS listener never arrives.
- **The ALB DNS name does not resolve.** Floci serves listeners on its own address; send
  `Host: <alb dns name>` to `floci:80`.
- **IAM action prefix for the tagging API**: Floci checks `tagging:GetResources`, while IAM
  and `policy.json` use `tag:GetResources`. Nuke's leftovers step is denied unless you add a
  test-only inline policy granting `tagging:GetResources` to `LaunchpadDeploymentRole`.
- **No ECS/ALB CloudWatch metrics**: the app page's metrics stay empty.
- **EKS is unsafe on a shared host**: Floci (2.6.0 and main) publishes each cluster's
  privileged k3s API server on every host interface (`0.0.0.0:6500+`) with no bind-address
  setting, and Docker-published ports bypass the host firewall. Running k3s in another
  container's network namespace avoids the port but k3s then fails to find its node IP. The
  EKS path is untested.
- **AssumeRoleWithWebIdentity (keyless trust) is not enforced** (Floci 2.6.0, checked 2026-12-16): it
  returns credentials for any token: a garbage string, a forged signature, a subject or audience the
  trust policy does not list, or an expired token. IAM OIDC providers and federated trust policies are
  stored and returned faithfully. So the lane proves the plumbing (the script's real AWS CLI calls and
  JMESPath queries, the provider and the merged trust document, Launchpad's unsigned STS call and its
  `iam:GetRole` trust check, which did refuse a subject the role does not list) but nothing about
  STS's own checks. Those need real AWS (`docs/KEYLESS_TRUST.md`).
- Not checked: NAT egress, security-group filtering
  (`FLOCI_NETWORK_SECURITY_GROUP_ENFORCEMENT_ENABLED`), CloudFormation quick-create, and
  full IAM parity. A pass here does not prove `policy.json` is sufficient on AWS.

## Driving the dashboard against the test stack

- **Build the frontend yourself.** The published `launchpad-frontend` image bakes in the
  production gateway URL, so the throwaway dashboard would call the live API. Build from the
  repo with `--build-arg BASE_REGISTRY=docker.io/library` and
  `--build-arg NEXT_PUBLIC_API_GATEWAY_URL=http://localhost:18080`, and set
  `SITE_ADDRESS=http://localhost:18080` in `.env` and that origin in place of the production
  one in `env/*.env`.
- **No host ports.** Reach Caddy with `ssh -L 127.0.0.1:18080:<caddy container ip>:18080`
  from your machine. Webhooks sent from inside Docker need `Host: localhost:18080`, or Caddy
  answers an empty 200 itself.
- **Mail.** Point `MAIL_HOST` at a Mailpit container on the internal network serving implicit
  TLS on 465 (`MP_SMTP_BIND_ADDR=0.0.0.0:465`, `MP_SMTP_TLS_CERT/KEY=sans:<host>`,
  `MP_SMTP_REQUIRE_TLS=true`, `MP_SMTP_AUTH_ACCEPT_ANY=true`) and set
  `NODE_TLS_REJECT_UNAUTHORIZED=0` on notification-service only; the transport always uses
  port 465.
- **Sign-in without GitHub.** Call `UserFacadeService.upsertUser` inside the auth container
  after `InitPublisher()` (or the Django services never get the user: "User Synchronization
  Required"), then open `/auth/callback#access_token=…&refresh_token=…`, as the OAuth
  callback would. Deploys then fail at "GitHub API returned status 401" (the token is fake)
  until the builder is stubbed.
- **Deploying from the UI.** Mount a `sitecustomize.py` into the application worker
  (`PYTHONPATH=/stub:/app`) that replaces the three builder methods above with ones returning
  a pre-pushed image's sha and digest, so Retry, Redeploy, rollback and signed webhooks all
  run through the real worker.

## Teardown

Floci starts containers through the socket. `compose down` does not remove them; they carry
`lpfloci.owner=lp-floci` or a `floci-aws-lpfloci-` name prefix.

```bash
$C down -v --remove-orphans
docker compose -f floci/docker-compose.floci.yml down -v
docker ps -aq --filter label=lpfloci.owner=lp-floci | xargs -r docker rm -f
docker ps -aq --filter name=floci-aws-lpfloci | xargs -r docker rm -f
docker volume ls -q | grep '^floci-aws-lpfloci' | xargs -r docker volume rm
docker network ls --format '{{.Name}}' | grep -E '^(lpfloci|floci-aws-lpfloci)' | xargs -r docker network rm
```
