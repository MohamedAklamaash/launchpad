# Teardown: deleting every trace of an infrastructure

Goal: after any infrastructure Launchpad creates, the customer (and our own tests) can remove every
billable bit of it, Launchpad's access into the account, and Launchpad's own data about it, on every
provider in the catalog (AWS, Google Cloud, Azure, bring-your-own Kubernetes).

Status: the port and the tag contract exist (this page). The generic orchestrator, the per-provider
implementations, the certificate API and the UI land in follow-up PRs; until then AWS runs the
existing Nuke pipeline (`api/services/nuke_worker.py`) and the other providers only have the
simulated path used by demo and mock infrastructures.

## The port

`api/cloud_providers/teardown.py` defines `TeardownPort`. Reach it only through the adapter:

```python
port = adapter_for(infra.cloud_provider).teardown(infra)
```

`CloudProviderAdapter.teardown` returns `SimulatedTeardown` for demo and mock infrastructures and
`UnavailableTeardown` otherwise; a provider overrides it with its real implementation
(`api/cloud_providers/<provider>/teardown*`).

| Method | Does | Mutates |
|---|---|---|
| `inventory(ctx)` | Everything that would be deleted, with cost per day. Dry-run calls only this. | never |
| `destroy(ctx)` | Terraform destroy plus what Terraform does not own (images, log groups, non-empty buckets, snapshots, certificates, DNS records we wrote). | yes |
| `sweep(ctx)` | Finds strays by the tag contract (below) and deletes them, even with Terraform state lost. | yes |
| `verify(ctx)` | Read-only leftover report (`VerifyReport`). | never |
| `revoke_access(ctx)` | Removes Launchpad's access: role/policy/OIDC provider, WIF pool + service account, app registration + role assignments, ServiceAccount/Role/RoleBinding. | yes |
| `verify_access_revoked(ctx)` | Proves the access is gone (e.g. the BYO token now gets 401). Default: ok. | never |
| `steps(ctx)` | Optional named sub-steps `(key, label, fn, resumable)` for live progress. Default: the five phases. | n/a |

Every method takes one `TeardownContext`: `infra`, `options` (`TeardownOptions.retain_snapshots`,
default **False**), `mock`, `emit(resource)` for per-resource progress, `app_artifacts`
(`[{app_id, name, image_repository, tags}]`, filled by the orchestrator from application-service) and
`scope_siblings` (other live infrastructures sharing `adapter.access_scope()`; shared state buckets
and access stay until the last one goes).

Rules every implementation follows:

- **Idempotent and resumable.** A "not found" is success. Any step can be re-run after a crash.
- **No dry-run flag.** Dry-run is the orchestrator calling `inventory()` alone, so `inventory()` must
  be complete and must never mutate.
- **Waiting is `Retryable(message, retry_after=seconds)`.** ENI/NAT/load-balancer drains, CloudFront
  disables: raise it and the orchestrator re-queues the step with backoff.
- **A cloud denial is `AccessRequired`.** The customer must re-run the *Refresh policy* script.
- **Access is revoked only after `verify().ok`.** While anything is left, Launchpad keeps the access
  it needs to retry. Wiping sealed credentials and identity is the orchestrator's last step, after
  `verify_access_revoked`, never part of `revoke_access`.
- **Customer-only removals are `status="manual"`** with the exact commands in `manual_commands`
  (e.g. an AWS role cannot delete itself; a namespace-scoped BYO token cannot delete its namespace).
  An all-manual `revoke_access` means "done, customer step pending", not a failure.

The global kill switch pauses provisioning and deploys; it never blocks teardown.

### Resource and VerifyReport

`Resource(kind, id, name, location, billable, usd_per_day, owner, status, reason, manual_commands, link)`
with `owner` in `terraform | sweep | access | data` and `status` in
`present | deleted | failed | retained | manual`. `to_dict()` also writes `type` (= `kind`) so the
existing Nuke leftover list keeps rendering.

`VerifyReport(leftovers, checked_scopes, unchecked_scopes, checker, checked_at)`: `ok` is true when no
leftover blocks and no scope went unchecked. A `retained` leftover (an opted-in snapshot, a
purge-protected Key Vault, a KMS key pending deletion) does not block, but is listed with its cost.
`checker` is `launchpad` or `customer_script`: `from_dict` stores a report posted by a customer-run
verifier script (the BYO namespace case).

### Snapshots

Default: **no retained snapshots.** Databases are destroyed without a final snapshot and any earlier
final snapshot Launchpad made is deleted. A customer who opts in (`retain_snapshots=True`) keeps
them; they show as `retained` with their cost per day, and the certificate says so.

## Tag contract

`shared/tag_contract.py`. Every resource Launchpad, Terraform or a build it starts creates carries
two tags (labels on GCP and Kubernetes):

| Provider `tag_style` (catalog) | Infra key | Managed key | App key |
|---|---|---|---|
| `colon` (AWS) | `launchpad:infra` | `launchpad:managed` | `launchpad:app` |
| `dash` (GCP, Azure) | `launchpad-infra` | `launchpad-managed` | `launchpad-app` |
| `k8s` (BYO) | `launchpad.dev/infra` | `launchpad.dev/managed` | `launchpad.dev/app` |

`tags_for(provider_id, infra_id, app_id=None)` renders them, `label_selector` gives the Kubernetes
selector, `required_keys` the pair every taggable resource must carry. Never hardcode a key: the
spelling is catalog data (`Provider.tag_style`), and a new provider picks a style there.
