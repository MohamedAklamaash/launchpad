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

## Fits within policy.json v1

`iam` only *reads* `launchpad-runtime`; the onboarding script creates both service accounts,
and the deployer cannot create accounts or set project IAM. No module creates firewall rules
(`compute.networkAdmin` cannot).

## What real validation needs

1. A GCP project with billing, and a credential. GCP onboarding today returns identity only
   (no key; WIF is the roadmap), so the worker has nothing to run Terraform as.
2. Grants missing from `api/cloud_providers/gcp/policy.json` v1:
   - Secret Manager (`roles/secretmanager.admin`): `cloud_sql` and `memorystore` write their
     connection secret there. v1 deliberately grants no Secret Manager.
   - A Terraform state bucket (GCS): create it plus object read/write on it.
   Each is a `version` bump and a `NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF` bump.
3. A first `apply` per compute type (`gke_autopilot`, `cloud_run`) with and without each
   database engine, then `destroy`, checking that outputs land on the Environment row.
