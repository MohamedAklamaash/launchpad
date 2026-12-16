# Customer-account Terraform: Google Cloud (Preview)

**Status: never applied.** Launchpad has no GCP project to run these against. They pass
`terraform fmt` and `terraform validate` in CI (job `check-terraform`) and nothing more.
The real path is wired end to end (keyless trust, state bucket, apply/destroy, runtimes, Cloud Build)
and an operator can turn it on (`docs/MULTICLOUD_REAL.md`), but it has never run against a real
project; see *What real validation needs* below.

## Module interface

Every module here and in `../azure/modules` takes the same inputs and returns the same
outputs, so one renderer can wire either provider from registry data:

| Role | GCP module | Inputs (besides `name`, `region`, `scope`, `labels`) | Outputs |
|---|---|---|---|
| network | `vpc` | `cidr` | `network_id`, `subnet_id`, `private_services_connection` |
| identity | `iam` | — | `workload_identity` |
| secrets | `secrets` | — | `secret_store_id` |
| registry | `artifact_registry` | — | `registry_url` |
| compute (kubernetes) | `gke_autopilot` | `network_id`, `subnet_id`, `workload_identity` | `cluster_id`, `endpoint` |
| compute (containers) | `cloud_run` | same | `cluster_id`, `endpoint` (null: each service has its own run.app URL) |
| database postgres/mysql | `cloud_sql` | `network_id`, `secret_store_id`, `engine`, `engine_version`, `instance_class`, `db_name` | `endpoint`, `port`, `secret_ref` |
| database redis | `memorystore` | same | `endpoint`, `port`, `secret_ref` |

`scope` is the customer's project id. `name` is `lp-<hash of the full infrastructure id>`,
never a UUID prefix (see the UUIDv7 rule in `CLAUDE.md`).

## VM (Docker host): `gce_docker`

`gce` compute (F10 *VM compute kind*): a Compute Engine instance from the Ubuntu 24.04 LTS family.
- Networking: a static external IP and a firewall rule for 80/443 only, targeted by a network tag.
- Access: OS Login and the serial console, with project SSH keys blocked; no SSH rule.
- Cloud-init installs Docker and a Caddy proxy (the same template as `ec2_docker` and `vm_docker`).
- It runs as `launchpad-runtime`.

Needs grants that policy.json v1 lacks:
- `roles/compute.instanceAdmin.v1`;
- `roles/compute.securityAdmin` (firewall rules; `networkAdmin` cannot create them).

## Fits within policy.json v1

`iam` only *reads* `launchpad-runtime`; the onboarding script creates both service accounts,
and the deployer cannot create accounts or set project IAM. No module creates firewall rules
(`compute.networkAdmin` cannot).

## How the worker runs it

`TerraformWorker.provision` / `destroy` hand any provider with a `terraform_layout` to
`api/services/layout_provisioner.py`, which only talks to the adapter ports:
`provisioning_credentials` (Terraform provider env vars), `ensure_state_backend`, and
`render_terraform` (`api/cloud_providers/terraform_layout.py` + `{gcp,azure}/terraform.py`).
The rendered roots for every compute type are committed under `examples/` and pinned by
`api/tests/test_terraform_layout.py`; regenerate with
`python -m api.cloud_providers.terraform_examples --write` from `infrastructure-service/`.

It is **off** unless `REAL_PROVISIONING_PROVIDERS` lists the provider (with Launchpad's OIDC issuer
configured, GCP's only trust); demo infrastructures take the simulation path. Terraform authenticates
with an `external_account` credential fed by a loopback endpoint of fresh Launchpad tokens. Differences from AWS, on purpose:
- a failed apply is **not** auto-destroyed (the message says resources stay in the account);
- no nuke parity (F10 defers it); Cloud SQL keeps `deletion_protection = true`, so destroying
  an infrastructure that still has a Cloud SQL database fails until that is lifted.

## Serverless runtime: Cloud Run operations

application-service runs Cloud Run deploy, rollback, sleep, wake, logs, metrics and domain mapping through the internal
`runtime-operation` broker in this service. The broker renders `api/cloud_providers/gcp/runtime_operations.json`,
an allowlist of request templates pinned by `api/tests/golden/runtime_ops/gcp_*.json`. Grants it relies on:
- `roles/run.admin`: services, traffic, and `setIamPolicy` for public `run.invoker`;
- `logging.viewer` and `monitoring.viewer`.

All three are in v1. Execution uses the deployer's keyless token (Workload Identity Federation).

Unverified until a real run:
- `scaling.scalingMode: MANUAL` with `manualInstanceCount: 0` as sleep;
- domain mappings, which are a Cloud Run preview feature.

## Image builds

Cloud Build in the customer's project (policy v5): the `build` layout role (`modules/cloud_build`) lets
`launchpad-builder` push to this infrastructure's repository; builds run through the broker's build
operations, and application-service uploads the source with a token downscoped to one object.

## What real validation needs

1. A GCP project with billing, and the setup command run with keyless access. Policy v6 carries
   every grant the modules need as far as the code shows: the state bucket (v4), Cloud Build (v5),
   Secret Manager for `lp-*` secrets (v6).
2. Unconfirmed until a real run: that IAM conditions on Secret Manager and on the `gce` custom role
   evaluate as intended at create time; the Cloud Run `MANUAL` scaling sleep; domain mappings.
3. A first `apply` per compute type (`gke_autopilot`, `cloud_run`) with and without each
   database engine, then `destroy`, checking that outputs land on the Environment row.
