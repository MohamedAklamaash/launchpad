# Inventory actions

Step one of letting Launchpad act as a simple UI over the customer's own cloud account: a small, safe
set of changes to resources that [Your cloud](DISCOVERY.md) already lists. AWS only for now; the design
is provider-neutral so GCP, Azure and BYO add theirs without touching the service or the dashboard.

## What it does (AWS)

| Action | Applies to | Refused when |
|---|---|---|
| Start, Stop, Reboot | EC2 instances | Launchpad-managed; the instance is not in the needed state (Reboot needs `running`; Start needs `stopped`); Stop on a member of an Auto Scaling group or an EKS node group (the group would just replace it) |
| Edit tags (add, change, remove) | EC2 resources (instance, volume, security group, Elastic IP, VPC, subnet, route table, gateways, endpoints, peering, NACL, TGW attachment), S3 bucket, RDS instance and cluster, ElastiCache replication group, ECS cluster, ECR repository, load balancer, CloudFront distribution, CloudWatch log group | Launchpad-managed; a reserved key (`aws:*`, `launchpad:*`, `launchpad-*`, `launchpad.dev/*`, `ManagedBy`); more than 20 changes in one call |
| Delete volume | EBS volume in state `available` | attached; Launchpad-managed |
| Delete security group | a group no network interface uses | `default`; in use by a network interface; referenced by another group's rules (AWS says `DependencyViolation`); Launchpad-managed |
| Release Elastic IP | an unassociated address | associated; Launchpad-managed |

Deletes need the resource's name (or id) typed exactly. They are the three leftovers that the
Findings tab already flags (`unattached_volume`, `unattached_ip`) or that AWS itself refuses to delete
while anything uses them. Not included, on purpose: S3 buckets (deleting one releases a globally unique
name and may be referenced by DNS, CloudFront or log delivery), databases, instances, anything with data
that is not already detached.

**Managed resources.** A resource whose live tags carry `launchpad:infra`, `launchpad:managed`,
`launchpad:app` or `ManagedBy=launchpad` is refused for every action, tags included: it is managed by
Launchpad (and its Terraform), so change it from its application or infrastructure page. The check
reads the live tags immediately before the change, never the cached snapshot.

## API

`POST /api/infrastructures/<id>/inventory/actions` (infrastructure-service
`api/views/discovery.py`, gateway route in `gateway-service/app/api/endpoints/infrastructure.py`):

```json
{"action": "stop", "kind": "ec2:instance", "resource_id": "i-0abc...", "region": "us-east-2"}
{"action": "tags", "kind": "ec2:volume", "resource_id": "vol-0abc...", "tags": {"team": "data"}, "remove_tags": ["old"]}
{"action": "delete", "kind": "ec2:volume", "resource_id": "vol-0abc...", "confirm_name": "scratch"}
```

Answer: `{outcome: "done" | "already", message, name, status, action, resource_id, simulated}`.
Errors carry a `code`: `invalid` (400), `managed`, `wrong_state`, `in_use`, `group_member`,
`confirmation_mismatch`, `not_found`, `not_listed` (409), `grant_missing` (403, with `needs`: the
provider actions that were refused), `rate_limited` (429), `failed` (502).

The inventory read (`GET .../inventory/`) carries what the dashboard renders: top-level `can_act` and
`action_catalog` (id, label, title, consequence in plain words, `destructive`, `typed_confirmation`,
`kinds`, `needs`), and per row `available_actions` (`id`, `enabled`, `reason`).

## Rules

- **Who:** owners and admins (`Capability.CLOUD_ACTIONS`, `shared/authz/org_matrix.py`, mirrored in
  `lib/org-matrix.ts`). Developers and viewers see the buttons disabled with the role hint; a user who
  cannot see the infrastructure gets the same 404 as an unknown id. With organizations off, the
  infrastructure's owner.
- **Only what the inventory has shown:** the `kind` and `resource_id` must match a row in a snapshot of
  that infrastructure, so an arbitrary id cannot be sent. The port then re-reads the resource live.
- **Idempotent by state:** Start on a running instance, Stop on a stopped one, a tag set that already
  holds, a delete of a resource that is already gone all answer `outcome: already`.
- **Audit:** every attempt, refusals and failures included, writes a `CloudActionEvent` (who, role,
  action, kind, resource id/ARN, region, tag changes, outcome, code, message, whether simulated) and an
  `audit.cloud_actions` log line. The STS session is named `launchpad-actions-<infra id>`, so CloudTrail
  tells actions apart from inventory reads (`launchpad-inventory-<id>`).
- **Snapshot:** after a real change every snapshot of the infrastructure is marked stale (rows kept), so
  the dashboard's ordinary reload reads the account again without spending the Refresh budget. Expect a
  transitional status (`stopping`, `pending`); the drawer shows the server's status at once and the
  reload replaces it. A demo deployment writes the change into the cached rows instead (it lasts until
  the snapshot's TTL).
- **Rate:** `RATE_BUDGET_INVENTORY_ACTION_LIMIT` per `RATE_BUDGET_INVENTORY_ACTION_WINDOW_SECONDS`
  (30 per 60 s) per user.

## Permissions

No policy bump. `LaunchpadDeploymentPolicy` already allows `ec2:*`, `s3:*`, `rds:*`, `elasticache:*`,
`ecs:*`, `ecr:*`, `elasticloadbalancing:*`, `logs:*` and the CloudFront tag actions on `*`, and IAM is a
union of allows: a second, tag-conditioned statement beside `ec2:*` would tighten nothing. A test
(`test_every_needed_action_is_already_allowed_by_the_policy`) fails if a future edit to `policy.json`
removes one of the actions this feature needs; that is when a version bump (and the script-ref bump) is
owed. If AWS refuses a call anyway (a customer narrowed the policy, or an SCP or permissions boundary
blocks it), the answer is `grant_missing`, and the dashboard says **Allow actions: refresh policy** with
the refused action and a button for the Refresh policy flow.

## Adding a provider

Implement `ActionPort` (`api/cloud_providers/actions.py`): `catalog()` (data), `availability(item)`,
`check_request`, `perform` (re-read live, refuse managed, idempotent) and `demo_effect`; return it from
the adapter's `action_port()` and give the adapter an `action_credentials()` with its own session name.
The service, the endpoint, the audit and the dashboard need no change.
