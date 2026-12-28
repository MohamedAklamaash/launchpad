# Fake clouds: running the real GCP and Azure adapters without an account

Google Cloud and Azure are Beta because nobody has run Launchpad against a billed project or
subscription. The fake clouds are the strongest free check we have: two local HTTP servers,
`deployment-services/fakecloud/gcp.py` and `deployment-services/fakecloud/azure.py`, emulate the control
planes the adapters talk to, and the **real** adapter code runs against them over HTTP.

## What runs against them

| Path | GCP | Azure |
|---|---|---|
| Keyless onboarding callback | STS token exchange (the token Launchpad signs is verified against its JWKS, audience and the provider's `attributeCondition`), IAM Credentials impersonation, pool listing (the broad-provider refusal), state bucket owner check | Entra client-credentials with a client assertion (verified against the app's federated credential and the JWKS), resource group read |
| Provisioning | `terraform validate` of the rendered root, with the pinned providers (no apply, no plan) | the same, plus the storage-account state backend PUTs |
| Runtime operations (the broker application-service calls) | Cloud Run v2 deploy, operation poll, `setIamPolicy`, rollback, sleep, wake, Cloud Logging, Cloud Monitoring, domain mapping | Container Apps PUT/poll, rollback, stop/start, Log Analytics query, Monitor metrics, custom domain |
| In-account builds | downscoped STS token, source upload, Cloud Build start/status/logs/cancel | ACR Tasks upload URL, blob PUT, scheduleRun, runs, log SAS, cancel |
| Cluster access | not covered here (the GKE read keeps its existing stub tests) | `listClusterUserCredential` and the AKS server-app token |
| Discovery | Compute, GKE, Cloud Run, Cloud SQL, Memorystore, forwarding rules; a disabled API becomes an *unsupported* section | every resource type by resource group with pinned api-versions; an unregistered provider becomes *unsupported* |
| Teardown and verifier | inventory, label sweep in dependency order, state objects last, verify | tag sweep in dependency order, state account last, verify |
| Failure paths | billing disabled, API disabled, quota, permission denied, each surfaced as the ErrorInfo reason and matched to a `failure_hint` | subscription disabled or missing, provider not registered, quota, authorization failed, each surfaced as the ARM `error.code` and matched to a `failure_hint` |

Tests: `api/tests/test_fakecloud_gcp.py`, `test_fakecloud_azure.py`, `test_fakecloud_terraform.py`
(infrastructure-service), marked `fakecloud`; CI job **Fake clouds (GCP, Azure over HTTP)** runs them with
`LAUNCHPAD_FAKECLOUD_TERRAFORM=1`. They also run in the normal `pytest` (no terraform needed; the
terraform test skips itself).

## The seam

`api/cloud_providers/<provider>/endpoints.json` names every control-plane host the adapter uses;
`api/cloud_providers/endpoints.py` resolves them. `CLOUD_API_ENDPOINT_URL_<PROVIDER>` (loopback `http://`
or `https://`) serves every service of that provider under `<override>/<service>`. Production refuses
any override at startup and in `check-env.sh`, exactly like `AWS_ENDPOINT_URL`.

Run the fakes standalone for a manual session:

```bash
cd deployment-services && python -m fakecloud --issuer https://launchpad.example.test --jwks /path/to/jwks.json
# prints CLOUD_API_ENDPOINT_URL_GCP / _AZURE to export for infrastructure-service. The stack must run MODE=prod
# (in MODE=dev every provider is simulated and nothing calls the fakes) with DEPLOY_ENV unset or demo: production refuses overrides.
```

## What the fakes cannot prove

- That Google or Microsoft accept these exact request bodies and api-versions. The shapes follow the
  public docs and the responses mirror documented ones, but an undocumented field requirement, a
  deprecated api-version or a regional difference would only show on a real account.
- IAM and Entra propagation delays, real quotas, billing states and organization policies.
- A real `terraform apply`: the roots validate against the provider schemas, nothing is planned or applied.
- The customer scripts' behaviour against real `gcloud` / `az` (they are tested against stubbed CLIs).
- Azure `registry_login` (an exchange against the customer's own `*.azurecr.io` host) and the GKE cluster read: outside the seam, stub tests only.

Status wording stays honest: GCP and Azure remain **Beta** until a real run; see
`scratchpad/lp-fakecloud-report.md` for the recommendation per target.
