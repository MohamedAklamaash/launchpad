# AWS teardown: deleting every trace of an infrastructure

The AWS implementation of the TeardownPort (`docs/TEARDOWN.md`). Code lives in
`deployment-services/infrastructure-service/api/cloud_providers/aws/teardown/`:

| File | Role |
|---|---|
| `resources.json` | The catalog: every AWS kind Launchpad can leave behind, whether it bills while idle, an approximate cost per day, the exact removal command, and the sweep order. Prices are us-east-1 list prices; usage (data, storage, requests) is extra. |
| `catalog.py` | Reads the catalog (`describe(arn)`, `manual_command`). |
| `generate.py` | Writes the catalog into `app_scripts/verify_cleanup.sh` (`--write`; CI runs `--check`). |
| `nuke.py` | The Nuke steps and their context (moved from `api/services/nuke_worker.py`). |
| `sweeper.py` | Deletes anything still tagged `launchpad:infra=<id>`, in dependency order, waiting for drains. |
| `scan.py` | The read-only scan behind `inventory()` and `verify()`. |
| `port.py` (next PR) | `AwsTeardown(TeardownPort)` over these steps; `AwsAdapter.teardown()` will return it once the generic orchestrator lands. |

## Steps (one NukeRun entry each, resumable)

| Step | Port phase | Removes |
|---|---|---|
| `apps` | destroy | App ECS services, images, app log groups (application-service) |
| `custom_domains` | destroy | CloudFront distribution, us-east-1 ACM certificate, the alias and validation records we wrote in the customer's zone |
| `databases` | destroy | Earlier final snapshots (skipped when the customer keeps snapshots) |
| `terraform_teardown` | destroy | App security group, EKS orphans (LBs/SGs the controller made), then `terraform destroy` with no final snapshot (unless kept) |
| `leftovers` | sweep | CodeBuild project, role and log group outside Terraform, app SG, app and cluster log groups, snapshots, task definitions |
| `sweep` | sweep | Anything still tagged `launchpad:infra=<id>` in the home region and us-east-1, in `sweep_order`: services and tasks, EKS node groups and clusters, CloudFront, databases, load balancers and target groups, instances and volumes, NAT gateways (waits for `deleted`), endpoints, Elastic IPs, ENIs, security groups (drops its rules when referenced), route tables, subnets (deletes their available ENIs), internet gateways, VPC, ECR (force), CodeBuild, S3 (every version), log groups, secrets (no recovery window), KMS keys (7-day schedule), workload IAM roles and policies. Never touches the state bucket and lock table, Launchpad's role/policy/OIDC provider, or Route 53 zones. |
| `state_backend` | sweep | This infra's state objects and lock rows; the whole bucket and table when it is the last infra in the account and region |
| `verify` | verify | Nothing: read-only scan. Leftovers block; `retained` ones (KMS key pending deletion, secret scheduled for deletion, snapshots the customer kept) are listed with their cost and do not block. A region that cannot be read blocks ("nothing left" cannot be claimed). |
| `deployment_role` | revoke_access | Only when verify is clean: `LaunchpadDeploymentRole`, its policy and our OIDC provider when this is the last infra; otherwise this infra's trust statement. A CloudFormation-managed role is a customer step (`status="manual"`, the stack's console link). |

Waits happen inside the sweep (20 s passes, 20 min cap); anything still draining afterwards
shows up in verify with its removal command, and re-running Delete everything resumes.

**Snapshots.** Default: none kept. `TeardownOptions(retain_snapshots=True)` makes
`terraform destroy` write a final `lp-final-<db id>` snapshot and keeps it; it is listed as
`retained` with its cost per day.

## Customer-side tools

- `app_scripts/verify_cleanup.sh` (read-only, CloudShell): every enabled region plus us-east-1,
  each leftover with `~$/day` and a `remove:` command, untagged probes (`lp-final-*` snapshots,
  retained automated backups, `launchpad-build-*` CodeBuild, EKS/Container Insights log groups,
  lock table), `--hostnames` for DNS records we wrote, `--format json`. Exit 0 clean, 2 billable,
  3 incomplete.
- `app_scripts/delete_aws_role.sh`: removes the role and policy; `LAUNCHPAD_REMOVE_ALL=1` also
  deletes the state buckets and lock tables, refusing while `ManagedBy=launchpad` resources remain.
  The OIDC provider is asked about (`LAUNCHPAD_REMOVE_OIDC_PROVIDER=1/0`).
  When another install or infrastructure still trusts the role (another `infra:<id>` subject or
  issuer, a foreign ExternalId, a statement bound to no infrastructure) or the trust policy cannot be
  read, the role, policy, OIDC provider and state stay and only this infrastructure's trust statement
  (`LAUNCHPAD_INFRA_ID`, set by the dashboard) is removed. Needs `python3`; without it the role stays.

## What the emulator and stubs prove, and what only real AWS can

Mock-verified (pytest with fake clients, stubbed CLI): ordering, drain waits, retries, skips,
retained classification, cost totals, exit codes, read-only-ness of the verifier, remove-all.

**Floci proof (2026-12-17, test host, floci 2.6.0, aws-cli 1.36):**
`deploy/ec2/floci/teardown_sweep_proof.py` simulates lost Terraform state. It creates 17 tagged
resources (VPC, 2 subnets, IGW, route table, NAT + EIP, two security groups that reference each
other, ALB + listener + target group, ECS cluster, versioned S3 bucket, log group, secret, KMS key,
workload IAM role), an untagged customer decoy, and the shared lock table. Then:
`verify_cleanup.sh --infra-id` exits 2 listing 7 billable leftovers (about $1.80/day); the sweeper
deletes all 17 in order (the security groups on the second pass, once their rules are dropped);
the decoy and the lock table survive; `verify_cleanup.sh` exits 0 with only the KMS key "scheduled
for deletion" and the lock table "expected". Run it with Floci on its own network and without the
Docker socket, so no child containers (and no disk) are used.

Floci gaps that matter here: Elastic IPs are missing from its tagging index (the scan, the sweeper
and the verifier now also ask EC2 by tag filter, which found this); a NAT gateway disappears
instead of passing through `deleted`; the tagging API keeps a deleted cluster's service; CodeBuild
`DeleteProject` rejects an ARN (the sweeper uses the name); IAM checks the `tagging:` prefix instead
of `tag:`. Not covered on Floci: ECR, ECS services/tasks, RDS/DocDB/ElastiCache, EKS and
CloudFront. These need child containers or have no emulation, so they are mock-verified only.

Only a real account confirms:
1. CloudFront disable -> Deployed -> delete timing (15-30 min) and the ETag dance.
2. NAT gateway `deleting` -> `deleted` (~1-2 min) before its EIP releases; Fargate/Lambda ENIs
   detaching after a service is gone (up to ~20 min for some services).
3. That the tagging API eventually drops deleted resources (tombstones) and how long that takes.
4. KMS / Secrets Manager scheduled deletion showing as free in Cost Explorer.
5. RDS final snapshot naming and `DeleteAutomatedBackups`; DocumentDB cluster member ordering.
6. SCP/permission-boundary denials surfacing as "policy refresh required".
7. That every action the sweeper calls is in `LaunchpadDeploymentPolicy` with the resource scope it
   needs (checked against policy.json's actions, not their conditions).

## Supervised real-run rehearsal (owner approval required)

Account 797781631637, region us-east-2, profile `aklamaash-gkm`. Nothing runs until the owner
says go. Do not use the production host for the worker's side effects beyond the normal flow.

**Cost.** Smallest infrastructure (VPC + 1 NAT + EIP + ALB + 1 Fargate task at 0.25 vCPU +
CloudFront, no database): about $2.10/day, so a 2-hour window costs about **$0.20-0.40**,
plus CloudFront/ALB request charges near zero. Worst case if teardown fails and nobody notices
for a day: about $2.10 more, which the verifier would show.

1. Preflight, read-only: `bash verify_cleanup.sh --regions us-east-2 --cost` (baseline; expect
   only the expected role/OIDC/state entries). Record the output.
2. In the dashboard create the smallest infrastructure (ECS Fargate, us-east-2, no database), let
   it provision; optionally deploy the hello-launchpad sample (adds CodeBuild, ECR image, log group).
3. Note the infra id. `bash verify_cleanup.sh --regions us-east-2 --infra-id <id>`: expect
   NAT, EIP, ALB, ECS service, CloudFront etc. listed as COSTS MONEY (this proves the verifier
   sees a live infra; exit 2).
4. Dry run: the dashboard's Delete everything checklist (`inventory()`); compare with step 3.
5. Delete everything. Watch the steps; time each (CloudFront is the slow one).
6. `bash verify_cleanup.sh --regions us-east-2 --infra-id <id> --cost`: expect exit 0, only
   `retained`/`expected` entries. Screenshot.
7. Optional, only if this is the last infra in the account and the owner wants Launchpad gone:
   `LAUNCHPAD_EXPECTED_ACCOUNT_ID=797781631637 LAUNCHPAD_REMOVE_ALL=1 bash delete_aws_role.sh`,
   then `bash verify_cleanup.sh --regions us-east-2` (exit 0, no Launchpad entries). This removes
   the production connection to the account; re-onboarding needs the setup script again.
8. Next day: Billing > Bills, us-east-2: NAT, ELB, Fargate, CloudFront lines stop.

Abort/cleanup if anything sticks: the verifier's `remove:` lines are the exact commands, in order.
