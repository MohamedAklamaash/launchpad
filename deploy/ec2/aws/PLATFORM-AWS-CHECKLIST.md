# Platform AWS checklist (optional, legacy)

**A default Launchpad host skips this whole file.** Launchpad needs no AWS account of its own:
- trust is keyless: customers' accounts trust tokens signed by Launchpad's OIDC issuer (RUNBOOK §4g);
- images build in each customer's account (a CodeBuild project per infrastructure);
- app URLs, DNS and TLS live there as well (`docs/APP_URLS_AND_DOMAINS.md`).

`check-env.sh` and the startup guards then require no platform value and no `ALLOW_NO_PLATFORM_AWS`.

Do this checklist only for the legacy path you keep:

| Legacy path | Turned on by | Needs | Steps |
|---|---|---|---|
| AssumeRole + ExternalId trust | `AWS_DEFAULT_TRUST_MODE=external_id`, or infrastructures connected before keyless trust that have not re-run Refresh | the platform IAM user, its keys and its principal ARN (uncomment them in `application.env` and `infrastructure.env`) | 1-4, 7-9 |
| Platform image builder (Kaniko on Launchpad's Fargate) | `LEGACY_PLATFORM_BUILDER_ENABLED=true` in `application.env` | the user plus `infra/platform-builder` and its `PLATFORM_BUILDER_*` outputs | all |
| Platform DNS zone | `LEGACY_PLATFORM_DNS_ENABLED=true` (RUNBOOK §4f) | `infra/platform-dns` in the DNS account and the dns-writer key | the DNS-writer parts of 7-8 |

Everything here is **APPROVAL**-gated: it creates billable or privileged AWS resources. Nothing in
this repo runs it for you.

`PLATFORM` below is the platform account: the one that already holds `infra/platform-builder`'s
previous state, `403260035234` in region `us-east-1`, unless you choose a new account. The DNS
account keeps only `infra/platform-dns`.

Recommended choices, taken as defaults:

| Choice | Pick | Why |
|---|---|---|
| Platform account | the existing platform account, not a new one | the builder, sources bucket and CloudTrail already assume it; a new account only adds an Organizations step |
| Region | `us-east-1` | both platform stacks default to it; the EC2 should sit in the same region |
| Platform identity | a **dedicated IAM user** `launchpad-platform`, never a human/admin user | the previous tfvars named `aklamaash-terraform`, a human admin user, as the builder principal. Its ARN is written into every customer's trust policy, so the name is permanent |
| Key restriction | the policy denies every call from outside the EC2's Elastic IP | a key copied off the host is then useless for the user's own calls |
| Where `terraform apply` runs | your laptop, with admin credentials that never touch the EC2 | the host holds only the dedicated user's key |

## 1. Elastic IP first

Allocate the Elastic IP (EC2, Elastic IPs, Allocate) **before** creating the user: the
policy pins it. An unattached Elastic IP costs about $3.60/month, so attach it to the instance
in the same sitting (runbook section 2).

## 2. Note two values

```bash
export PLATFORM_ACCOUNT_ID=<12 digits>     # aws sts get-caller-identity, on the admin profile
export ELASTIC_IP=<the address from step 1>
```

## 3. Create the platform user (no console access, no policy yet)

```bash
aws iam create-user --user-name launchpad-platform --tags Key=app,Value=launchpad
```

Its ARN is `arn:aws:iam::$PLATFORM_ACCOUNT_ID:user/launchpad-platform`. This is
`LAUNCHPAD_PLATFORM_PRINCIPAL_ARN` and `launcher_principal_arn`.

## 4. Attach the policy

```bash
deploy/ec2/aws/render-platform-policy.sh "$PLATFORM_ACCOUNT_ID" "$ELASTIC_IP" > /tmp/platform-policy.json
aws iam put-user-policy --user-name launchpad-platform \
  --policy-name launchpad-platform --policy-document file:///tmp/platform-policy.json
rm /tmp/platform-policy.json
```

What the four statements do:

- `AssumeCustomerDeploymentRole`: `sts:AssumeRole` into `LaunchpadDeploymentRole` in any
  customer account. Each customer's own trust policy still requires the ExternalId (the
  infrastructure id), which is what keeps one customer out of another's account.
- `AssumeBuilderLauncher`: `sts:AssumeRole` into the builder launcher role, which carries the
  ECS, log and S3 grants for builds. Created by the builder stack in step 6; the name is fixed.
- `WriteBuildSources`: `PutObject`/`DeleteObject` on `sources/*` of the builder bucket only.
  The builder README says this user holds no direct grants, but `aws/github_source.py` uploads
  the source tarball with the user's own keys, so the grant is required. It is prefix-scoped.
- `DenyOutsideTheHost`: an explicit deny for any call not coming from the Elastic IP. It binds
  only the user's own calls (AssumeRole, the S3 write); role sessions it has already issued are
  separate principals and are not affected.

Two things it deliberately does not do: no `iam:*`, no `s3:ListBucket` or `GetObject`.

## 5. Mirror Kaniko and pick digests

The builder stack needs two image digests. `crane` is the tool the builder README uses.

```bash
aws ecr describe-repositories --repository-names launchpad-platform-builder-kaniko-mirror 2>/dev/null \
  || echo "repo is created by the first apply (step 6a)"
# after step 6a:
crane copy <upstream kaniko reference, confirm against the Chainguard fork's README> \
  "$(terraform -chdir=infra/platform-builder output -raw kaniko_mirror_repository_url):latest"
crane digest "$(terraform -chdir=infra/platform-builder output -raw kaniko_mirror_repository_url):latest"
crane digest public.ecr.aws/aws-cli/aws-cli:<tag you chose>
```

Digests only, never tags.

## 6. Apply the builder stack

`cp deploy/ec2/aws/platform-builder.tfvars.example ~/.launchpad-secrets/platform-builder.tfvars`, then
fill in the account id and digests. Two-phase, because the mirror repository does not exist yet
for the first apply:

```bash
cd infra/platform-builder
terraform init
# 6a: create everything except a useful digest. Use a placeholder digest of 64 zeros, then mirror.
terraform apply -var-file="$HOME/.launchpad-secrets/platform-builder.tfvars"
# 6b: after step 5 gives you the real digest, set kaniko_image_digest and apply again.
terraform apply -var-file="$HOME/.launchpad-secrets/platform-builder.tfvars"
```

Cost: one NAT gateway, about $1.10/day. `terraform destroy` removes it.

## 7. Create the access keys (out of band, never in terraform state)

```bash
aws iam create-access-key --user-name launchpad-platform    # platform user
# DNS writer: use the DNS account's admin profile
aws iam create-access-key --user-name launchpad-platform-dns-writer
```

Put each pair straight into your password manager and into the matching host env file
(section 8 below); never into chat, a shell history or a repo. Then retire the old local keys:
`~/.launchpad-secrets/platform-key.txt` and `dns-writer-key.txt` were issued for the dev
machine, so deactivate them (`aws iam update-access-key --status Inactive`) once the host
works, then delete them.

## 8. Fill the host env files

From `terraform -chdir=infra/platform-builder output`:

| `application.env` key | Source |
|---|---|
| `PLATFORM_BUILDER_SOURCE_BUCKET` | `sources_bucket_name` |
| `PLATFORM_BUILDER_AWS_REGION` | `us-east-1` |
| `PLATFORM_BUILDER_SOURCE_PREFIX` | `source_prefix` (`sources`) |
| `PLATFORM_BUILDER_LAUNCHER_ROLE_ARN` | `arn:aws:iam::$PLATFORM_ACCOUNT_ID:role/launchpad-platform-builder-launcher` |
| `PLATFORM_BUILDER_CLUSTER` | `cluster_name` |
| `PLATFORM_BUILDER_TASK_DEFINITION` | `task_definition_family` |
| `PLATFORM_BUILDER_SUBNET_IDS` | `private_subnet_ids` (comma-separated, no spaces) |
| `PLATFORM_BUILDER_SECURITY_GROUP_ID` | `task_security_group_id` |
| `PLATFORM_BUILDER_LOG_GROUP` | `log_group_name` |

| Key | Goes in | Value |
|---|---|---|
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | `application.env` and `infrastructure.env` | the `launchpad-platform` key |
| `LAUNCHPAD_PLATFORM_PRINCIPAL_ARN` | `infrastructure.env` | `arn:aws:iam::$PLATFORM_ACCOUNT_ID:user/launchpad-platform` |
| `PLATFORM_DNS_ZONE_ID`, `PLATFORM_DNS_ACCOUNT_ID` | `dns-writer.env` | `terraform -chdir=infra/platform-dns output` |
| `PLATFORM_DNS_ACCESS_KEY_ID`, `PLATFORM_DNS_SECRET_ACCESS_KEY` | `dns-writer.env` only | the DNS writer key |

## 9. Verify, from the host

```bash
# Works: the dedicated user can assume the launcher role from the Elastic IP.
AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=... \
  aws sts assume-role --role-arn arn:aws:iam::$PLATFORM_ACCOUNT_ID:role/launchpad-platform-builder-launcher \
  --role-session-name check --query Credentials.Expiration
```

Then run the same command **from your laptop**: it must fail with `AccessDenied` (the
`DenyOutsideTheHost` statement). If it succeeds, the policy is not attached or the IP is wrong.

## Operating notes

- **Rotation:** replace the key at least every 90 days (create the second key, update the env
  file, redeploy, deactivate then delete the old one). The IP condition limits a leak; it is not a
  reason to skip rotation.
- **Alerts:** add a CloudTrail/EventBridge alert on `AssumeRole` by `launchpad-platform` from any
  IP other than the Elastic IP, and an AWS Budget alarm at $90/month.
- **If the Elastic IP ever changes:** re-render and re-put the policy first, or every call fails.
- **Optional follow-up (needs a terraform apply in the DNS account):** add the same
  `aws:SourceIp` deny to the DNS writer's policy in `infra/platform-dns/main.tf`.
