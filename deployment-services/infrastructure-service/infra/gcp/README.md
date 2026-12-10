# Customer-account Terraform: Google Cloud (Preview)

**Status: never applied.** Launchpad has no GCP project to run these against. They pass
`terraform fmt` and `terraform validate` in CI (job `check-terraform`) and nothing more.
GCP in the dashboard is Preview and runs on the demo simulation; see *What real validation
needs* below before treating any of this as working.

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

It is **off** unless `REAL_PROVISIONING_PROVIDERS` lists the provider, and unreachable today
anyway: Preview providers refuse onboarding outside demo deployments, and demo
infrastructures take the simulation path. Differences from AWS, on purpose:
- a failed apply is **not** auto-destroyed (the message says resources stay in the account);
- no nuke parity (F10 defers it); Cloud SQL keeps `deletion_protection = true`, so destroying
  an infrastructure that still has a Cloud SQL database fails until that is lifted.

## Serverless runtime: Cloud Run operations

application-service runs Cloud Run deploy, rollback, sleep, wake, logs, metrics and domain mapping through the internal
`runtime-operation` broker in this service. The broker renders `api/cloud_providers/gcp/runtime_operations.json`,
an allowlist of request templates pinned by `api/tests/golden/runtime_ops/gcp_*.json`. Grants it relies on:
- `roles/run.admin`: services, traffic, and `setIamPolicy` for public `run.invoker`;
- `logging.viewer` and `monitoring.viewer`.

All three are in v1. Execution refuses today, because there is no credential.

Unverified until a real run:
- `scaling.scalingMode: MANUAL` with `manualInstanceCount: 0` as sleep;
- domain mappings, which are a Cloud Run preview feature.

## Image push (none yet)

There is no GCP `registry_login`. The only GCP token Launchpad could mint is the deployer service account's
`cloud-platform` token, and giving it to application-service for a docker push would hand over the deployer's
whole power. A push-only identity (an `artifactregistry.writer` service account, impersonated) has to exist first.

## What real validation needs

1. A GCP project with billing, and a credential. GCP onboarding today returns identity only
   (no key; WIF is the roadmap), so `GcpAdapter.provisioning_credentials` refuses with that
   message and the worker never runs Terraform. `ensure_state_backend` is not implemented for
   GCP either (base-class refusal); the GCS bucket name is fixed (`lp-tfstate-<hash of the
   project id>`) and its bootstrap must check the bucket belongs to the customer's project.
2. Grants missing from `api/cloud_providers/gcp/policy.json` v1:
   - Secret Manager (`roles/secretmanager.admin`): `cloud_sql` and `memorystore` write their
     connection secret there. v1 deliberately grants no Secret Manager.
   - A Terraform state bucket (GCS): create it plus object read/write on it.
   Each is a `version` bump and a `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF` bump.
3. A first `apply` per compute type (`gke_autopilot`, `cloud_run`) with and without each
   database engine, then `destroy`, checking that outputs land on the Environment row.
