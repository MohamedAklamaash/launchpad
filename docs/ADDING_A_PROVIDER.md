# Adding a provider

Launchpad keeps provider-specific code in a fixed set of places: one catalog entry, one adapter, policy data,
an onboarding script, a demo simulation and a frontend registry entry. Everything else (the
onboarding callback, the provisioning worker, the wizard, the capabilities API, the stale-policy
flag, the demo seed) reads the registry and has no `if provider == ...` branches. A test enforces
that (step 9).

This recipe follows the most recent addition, **bring your own Kubernetes** (provider `byo`,
#327 backend and #328 dashboard), so every step points at real code. Paths are from the repo
root; `IS` = `deployment-services/infrastructure-service`, `AS` =
`deployment-services/application-service`, `FE` = `launchpad-frontend`.

A new provider starts as **Preview** (no real path yet) and becomes **Beta** once it has one: live,
real-capable, not yet verified on a real account. Only `GA` changes gating; Preview and Beta both run
end to end on demo deployments (simulated), and by default `available()` refuses them everywhere else. A real path opens only when the provider id is
listed in `REAL_PROVISIONING_PROVIDERS` and the adapter's `real_path_configured()` says this
deployment can reach it (GCP: Launchpad's OIDC issuer; Azure and `byo`: always). GCP and Azure do this
today (status `BETA`), and neither has run against a real account (`docs/MULTICLOUD_REAL.md`). `byo` is `GA`
but keeps the opt-in through `requires_operator_opt_in = True` on its adapter: a GA provider that reaches
infrastructure Launchpad did not create stays an operator decision, while its label says what has been proven.

## 1. Catalog entry

`deployment-services/shared/cloud_catalog.py` is the single source of truth both backends and
the dashboard read (through `GET /api/infrastructures/capabilities`).

```python
"byo": Provider(
    id="byo", label="Your Kubernetes cluster", status=GA, regions=[],
    compute=(Compute("byo_k8s", "Kubernetes (your cluster)", KUBERNETES),),
    databases=(),
    onboarding_script="create_k8s_service_account.sh", onboarding_shell="bash",
    default_compute="byo_k8s",
),
```

- `compute` lists the targets with a kind: `CONTAINERS`, `KUBERNETES` or `VM`. The kind picks the
  runtime and the exit-export format; a compute can be `PREVIEW` on a GA or Beta provider (the VM kinds: AWS `ec2`, GCP `gce`, Azure
  `azure_vm`); `status_of(compute_type)` gives the status that applies to one target.
- `databases` and `database_options` list the managed engines, versions and classes offered.
- Add the ids to `deployment-services/shared/enums/cloud_provider.py` and
  `shared/enums/orchestrator.py`, then a migration in each Django service, because both use
  them as model choices (`byo`: `IS/api/migrations/0050_byo_kubernetes.py`,
  `AS/api/migrations/0051_byo_kubernetes.py`).

## 2. Adapter

Write one class in `IS/api/cloud_providers/adapters/<provider>.py` and add one line to `ADAPTERS` in
`IS/api/cloud_providers/registry.py`.

Pick the base class in `adapters/base.py`:

| Base | Gives you |
|---|---|
| `CloudProviderAdapter` | Every port with a safe default: refusal, `ProvisioningUnavailable`, catalog lookups. AWS uses it because it keeps its own native paths. |
| `SimulatedCloudAdapter` | Demo provisioning from four hooks (step 5). |
| `IdentityCallbackAdapter` | All of the above plus a generic onboarding callback. You implement `validate_identity(code, identity, credentials, is_mock) -> (public, secret)`; the base checks the provider claim, refuses mock runs outside demo, seals the secret, burns the token and finishes onboarding. GCP, Azure and BYO use it. |

The ports a provider usually overrides:

- **Onboarding:** `normalize_code` (what the account/project/cluster id looks like),
  `validate_identity`, `resolve_region`.
- **Policy:** `policy_module_path` pointing at the policy data (step 3).
- **Provisioning:** `terraform_layout` (step 4) or, like `byo`, `provisioner_for` returning
  its own provisioner (`cluster_attach_provisioner`); `provisions_for_real`,
  `provisioning_credentials`, `ensure_state_backend`.
- **Runtime brokering:** `cluster_access`, `runtime_context`, `runtime_token`,
  `brokers_runtime` and `run_runtime_operation`, for runtimes that reach the account through
  infrastructure-service instead of holding credentials.
- **Exit and evidence:** `exit_context`; files come from `exit.json` and `exit_render`.
- **Gates:** `available` (GA, Beta or Preview on demo, or listed in `REAL_PROVISIONING_PROVIDERS` with
  `real_path_configured()`), `unavailable_message`, and `compute_enabled` (a VM target needs demo
  mode, or `VM_ENABLED` plus a real provisioner).
- **Keyless trust:** `default_trust_mode` / `trust_status` (what the dashboard exports to the script),
  and `terraform_session`, which can swap a short-lived token for a loopback endpoint that serves
  fresh Launchpad OIDC tokens for one run (`api/services/oidc_token_server.py`; Azure keyless and
  GCP use it).

## 3. Policy data

Every provider declares what it asks the customer to grant, as data, under
`IS/api/cloud_providers/<provider>/`:

- `policy.json`: the grants per compute type, with `version`, `version_hashes` and `document_hashes`.
- `policy_data.py`: `COMPUTE_TYPES`, `current_version()` and `required_version_for(compute)`. Copy
  `byo/policy_data.py`.
- `render.py`: turns the data into the onboarding script's role definition and the `/security`
  summary.

Then run:

```bash
python deployment-services/infrastructure-service/api/cloud_providers/cloud_policy_generate.py --write
```

The generator finds every directory with a `render.py`. It checks that `COMPUTE_TYPES` matches
the catalog and refuses changed grants without a version bump. It regenerates
`FE/lib/cloud-policy-summary.ts`. CI runs it with `--check`. The stale-policy flag on the
dashboard then works for the new provider with no extra code, per compute type. AWS is the one
exception: its policy has its own generator (`aws/iam_policy/generate.py`, see `CLAUDE.md`).

## 4. Terraform (if the provider provisions infrastructure)

Providers that build a network, cluster and registry declare a `TerraformLayout` in
`IS/api/cloud_providers/<provider>/terraform.py` (see `gcp/terraform.py`). The layout names
modules per role (`network`, `identity`, `secrets`, `registry`), per compute target and per
database engine. The modules themselves live in `IS/infra/<provider>/`.

`terraform_layout.render_root` builds the root module for every layout provider the same way, and
its outputs are named after the environment columns the worker reads.

- Regenerate the golden roots: `python -m api.cloud_providers.terraform_examples --write` (from
  `IS/`).
- Add the new module and example paths to the `check-terraform` job in
  `.github/workflows/ci.yml`.
- `LayoutProvisioner` runs apply only when `provisions_for_real` is true, that is, when the
  provider is in `REAL_PROVISIONING_PROVIDERS`.

`byo` has no layout: the cluster already exists, so its provisioner only checks it can reach
the cluster and records the endpoint.

## 4b. App URLs and custom domains (optional)

A provider that can put a CDN in the customer's account in front of its load balancer sets
`app_cdn_computes` and `app_cdn_min_policy_version` on its adapter, and its Terraform outputs
`app_domain` / `origin_verify_header`. For custom domains it sets `cdn_certificate_region`
and implements `customer_dns()` for its DNS service. Without them, apps keep their endpoint
URL and custom domains stay unavailable. See `docs/APP_URLS_AND_DOMAINS.md`.

## 5. Demo simulation

On demo deployments every provider runs without cloud calls. A `SimulatedCloudAdapter`
supplies four hooks, and the base class turns them into staged provisioning logs, environment
outputs and database endpoints:

```python
def demo_names(self, infra, region, compute_type) -> dict:      # name, network, cluster, registry, endpoint
def demo_database_host(self, db, region, account_id, suffix) -> str:
def demo_secret_ref(self, db, region, account_id, suffix) -> str:
def demo_stage_lines(self, infra, region, names) -> list:       # the provisioning log lines
```

Use the provider's real host and resource-name shapes, built from hashes of full ids, never a UUID
prefix (`CLAUDE.md` *Conventions*). The provisioning log's last line names outputs by role
(`network, cluster, endpoint, registry`), from `output_log_names`.

On the application side, add a simulated runtime in `AS/api/runtimes/<provider>.py` (a
`SimulatedRuntime` with `label`, `url_templates` and `service_templates`; `byo.py` is nine
lines). Register it in `PROVIDER_RUNTIMES` in `AS/api/runtimes/registry.py`. A real runtime goes in
`REAL_RUNTIMES` keyed by `(compute kind, provider)`; it is used only for a non-mock
infrastructure whose provider is in `REAL_PROVISIONING_PROVIDERS`. For anything else,
`select_runtime` raises `PreviewRuntimeUnavailable` and the app shows *Failed* with the reason.
VM targets use `KIND_RUNTIMES` (demo), which apply to every provider. A real runtime whose provider needs no
listing (AWS `ec2`) sets `needs_provider_opt_in = False`; a runtime that records `runtime_ref` in `runtime_refs`
owns its cleanup through `cleanup(session, refs)`, which the worker and app deletion find with `runtime_by_ref`.

## 6. Onboarding script

Add `app_scripts/create_<...>.sh`: the one command the customer runs. It reads the
dashboard's `LAUNCHPAD_*` exports, creates the scoped identity, and posts
`{infra_id, onboarding_token, provider, account_id, identity, policy_version, mock}` to
`LAUNCHPAD_CALLBACK_URL`. Requirements, all met by the existing scripts:

- idempotent: a re-run converges and doubles as the policy refresh (`LAUNCHPAD_API_KEY`);
- an HTTPS-only callback;
- `LAUNCHPAD_MOCK=1` skips every cloud call for demo infrastructures, and production refuses
  such runs;
- no secrets on argv.

**Account preflight.** Before it changes anything, the script should check, read-only, the
things that would otherwise fail provisioning minutes later. `create_aws_role.sh`
(`_preflight_aws`, `PREFLIGHT_VERSION`) is the reference:

- the deployment region (`LAUNCHPAD_REGION`, which the dashboard exports) and the services the
  provider's Terraform uses are reachable, so an organization policy denial (an AWS SCP) fails
  with the regions that do work;
- the quotas the first provisioning consumes;
- leftovers from earlier infrastructures;
- a cost-while-running line.

Print `[PASS]`/`[WARN]`/`[FAIL]`/`[SKIP]`/`[INFO]` lines. Only `FAIL` stops the script, and only on
a first onboarding, before any change; refresh runs only warn. A read the customer's identity may
not make is a `SKIP`. Honour `LAUNCHPAD_SKIP_PREFLIGHT=1` and `LAUNCHPAD_PREFLIGHT_ONLY=1`, skip
under `LAUNCHPAD_MOCK=1`, and bump the version when the checks change. The GCP script has one
(`_preflight_gcp`: billing, the organization policies on workload identity providers and locations,
APIs); the Azure and BYO scripts have none yet.

Test it against a stubbed CLI, like `app_scripts/tests/test_k8s_service_account_script.sh` with
`fake_kubectl.sh`, and add the test to the `test-onboarding-script` job.

## 7. Dashboard

The dashboard reads the provider from `FE/lib/providers/`:

- add `FE/lib/providers/<provider>.ts`, a `ProviderAdapter` (`types.ts`) with:
  - label, `shortLabel` and `mark` for badges;
  - the id field and its validation;
  - per-compute descriptors (`endpointLabel`, sizing, whether databases are offered);
  - feature flags (`policyRefresh`, `evidencePack`, `exitExport`, `cloudFormation`);
  - disconnect copy;
  - `onboarding.bootstrapEnv` / `refreshEnv` (the exports the script reads);
- add it to `PROVIDER_ADAPTERS` in `FE/lib/providers/index.ts`;
- add its ids to the `CloudProvider` and `ComputeType` unions in `FE/types/infrastructure.ts`.

Components never name a provider (`docs/UI_DESIGN.md`). The wizard, badges, connection panel,
mock notice and `/security` sections all render from the registry and the generated policy
summary. If the e2e wizard spec should cover it, the spec is data-driven from the
capabilities response (`e2e/tests/wizard.spec.ts`).

## 8. Docs and configuration

- `docs/ONBOARDING_<PROVIDER>.md`: what the script creates, how to disconnect, and an honest
  status banner (Beta: live, real-capable, not yet verified on a real account; tested against stubs
  and demo mode).
- New settings go in `IS/core/settings.py` and `env.example`. For production, also add them to
  `deploy/ec2/env/*.env.example`, `check-env.sh` and `gen-env.py`.
- Update `plan/README.md` and the provider list in `README.md`.
- Failure hints: add `deployment-services/shared/errors/hints/<provider>.json` with the
  provider's common errors (policy denials, quotas, missing permissions), each with a reason and
  a next step. Without it the provider still gets the provider-neutral `common.json` rules.

## 9. Tests that keep it generic

These fail if the new provider is wired in only halfway:

| Test | Asserts |
|---|---|
| `IS/api/tests/test_cloud_provider_ports.py` | Every catalog provider has exactly one adapter. No new provider or compute branches outside `api/cloud_providers/` (a ratchet on existing counts). |
| `AS/api/tests/test_multicloud_demo_runtime.py` | Every provider has a runtime (`missing_runtimes() == []`). |
| `IS/api/tests/test_cloud_policy_data.py`, `test_policy_generator.py` | Policy data matches the catalog, versions are bound to content. |
| `IS/api/tests/test_terraform_layout.py` | Layouts match the catalog, golden roots match the renderer, every output has a neutral log name. |
| `IS/api/tests/test_cross_provider_isolation.py` | A token, identity or demo row of one provider is never accepted for another. Add your provider's cases. |
| `IS/api/tests/test_multicloud_catalog_and_create.py` | Create validation and capabilities per provider. |

Add the provider's own tests next to these (`test_byo_kubernetes.py`, `AS/.../test_byo_kubernetes_runtime.py`).

The ratchet in `test_cloud_provider_ports.py` matches `CloudProvider.(AWS|GCP|AZURE)` and literal
comparisons. A branch on a new provider id would slip past it, so review for that by hand.

## What `byo` touched

#327 changed 49 files (+3552/-70), and #328 changed 17. Outside its own new files (adapter,
policy data, provisioner, runtime, script, tests, guide), `byo` added:
- one catalog entry and two enum values;
- one line in each registry: `ADAPTERS`, `PROVIDER_RUNTIMES`, `REAL_RUNTIMES`, `PROVIDER_ADAPTERS`;
- two migrations.

It also added brokering hooks to the base adapter, which every provider now shares. No view,
worker or wizard code learned the word `byo`.
