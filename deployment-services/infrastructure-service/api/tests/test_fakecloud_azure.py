"""The real Azure adapter, end to end over HTTP, against a fake Entra + ARM + Log Analytics
(deployment-services/fakecloud/azure.py) reached through CLOUD_API_ENDPOINT_URL_AZURE: keyless onboarding
(Launchpad's client assertion is verified against the app's federated credential and JWKS, the resource
group is read), the Terraform state backend, the Container Apps runtime operations the broker serves
application-service, ACR Tasks build operations, AKS cluster access, discovery, teardown and the leftovers
verifier, and the answers a real subscription gives when it is disabled, unregistered, over quota or the
role is missing, turned into plain-language hints.

What this proves: Launchpad's side of every request and response, with real tokens and real HTTP.
What it cannot prove: that Microsoft accepts these exact bodies. Mark: fakecloud (CI job test-fakecloud)."""
import base64
import os
import sys
import types
import uuid
from unittest.mock import MagicMock, patch

import pytest
import requests
from api.cloud_providers import discovery as d
from api.cloud_providers.registry import ADAPTERS
from api.cloud_providers.teardown import TeardownContext
from api.cloud_providers.terraform_layout import resource_name
from api.services import oidc_issuer
from api.tests.test_oidc_issuer import _pem
from api.views.infrastructure import infrastructure_onboarding_callback
from api.views.infrastructure_internal import (
    infrastructure_cluster_access,
    infrastructure_runtime_operation,
)
from fakecloud.azure import FakeAzure
from rest_framework.test import APIRequestFactory
from shared.errors.failure_hints import explain_failure

pytestmark = [pytest.mark.django_db, pytest.mark.fakecloud]


def _production_mode(monkeypatch):
    """MODE=prod for every module that holds app_config (some bind it at import): nothing is simulated,
    credential keys are required, mock script runs are refused."""
    import dataclasses

    from api.common.envs import application

    original = application.app_config
    replaced = dataclasses.replace(original, mode="prod")
    for name, module in list(sys.modules.items()):
        held = getattr(module, "app_config", None) if (name == "api" or name.startswith("api.")) else None
        if held is not None and (held is original or getattr(held, "mode", None) in ("dev", "prod")):
            monkeypatch.setattr(module, "app_config", replaced)

ISSUER = "https://launchpad.example.test"
SUBSCRIPTION = "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"
TENANT = "11111111-2222-4333-8444-555555555555"
CLIENT = "c0ffee00-1234-4321-8888-0123456789ab"
RG = "launchpad-acme"
REGION = "westeurope"
GROUP = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{RG}"
SIGNING_PEM = _pem()
factory = APIRequestFactory()


@pytest.fixture
def cloud(monkeypatch, settings):
    from api.services.provider_onboarding import _credential_keys
    from shared.crypto.github_token import seal

    previous = sys.modules.get("api.services.infra_queue")
    fake_queue = types.ModuleType("api.services.infra_queue")
    fake_queue.InfraQueue = MagicMock()
    fake_queue.InfraQueue.enqueue_provision.return_value = True
    sys.modules["api.services.infra_queue"] = fake_queue
    monkeypatch.setattr("shared.ratelimit.budget.customer_call_budget", lambda *a, **k: None)
    monkeypatch.setattr("api.messaging.producer.producer.infra_producer", MagicMock())
    _production_mode(monkeypatch)
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("LAUNCHPAD_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("LAUNCHPAD_OIDC_SIGNING_KEYS", seal(SIGNING_PEM, _credential_keys(), aad=oidc_issuer.SIGNING_KEY_AAD))
    oidc_issuer._load_keys.cache_clear()
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"azure"})
    settings.DEMO_MODE = False
    settings.AZURE_DEFAULT_TRUST_MODE = "web_identity"
    settings.ORGS_ENABLED = False

    fake = FakeAzure(tenant_id=TENANT, subscription_id=SUBSCRIPTION, issuer=ISSUER, jwks_provider=oidc_issuer.jwks)
    fake.resource_group(RG, location=REGION)
    fake.start()
    monkeypatch.setenv("CLOUD_API_ENDPOINT_URL_AZURE", fake.url)
    try:
        yield fake
    finally:
        fake.stop()
        oidc_issuer._load_keys.cache_clear()
        if previous is not None:
            sys.modules["api.services.infra_queue"] = previous
        else:
            sys.modules.pop("api.services.infra_queue", None)


def _infra(*, compute="container_apps", keyless=False, environment=False):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name=f"i-{uuid.uuid4().hex[:6]}", cloud_provider="azure", compute_type=compute,
        max_cpu=4, max_memory=8, code=SUBSCRIPTION, region=REGION, organization_id=uuid.uuid4(),
    )
    if keyless:
        Infrastructure.objects.filter(id=infra.id).update(
            is_cloud_authenticated=True, policy_version=ADAPTERS["azure"].current_policy_version(),
            provider_identity={"tenant_id": TENANT, "subscription_id": SUBSCRIPTION, "client_id": CLIENT,
                               "resource_group": RG, "trust_mode": "web_identity"})
        infra.refresh_from_db()
    if environment:
        name = resource_name(infra.id)
        cluster = (f"{GROUP}/providers/Microsoft.App/managedEnvironments/{name}-env" if compute == "container_apps"
                   else f"{GROUP}/providers/Microsoft.ContainerService/managedClusters/{name}")
        Environment.objects.create(
            infrastructure=infra, status="ACTIVE", vpc_id=f"{GROUP}/providers/Microsoft.Network/virtualNetworks/{name}-vnet",
            cluster_arn=cluster, ecr_repository_url=f"lp{uuid.uuid4().hex[:12]}.azurecr.io", build_project="acr",
        )
    return infra


def _register(cloud, infra):
    """What create_azure_service_principal.sh leaves behind for one infrastructure."""
    cloud.app_registration(CLIENT, federated_subject=f"infra:{infra.id}")


def _onboard(infra):
    body = {"infra_id": str(infra.id), "onboarding_token": infra.issue_onboarding_token(), "account_id": SUBSCRIPTION,
            "provider": "azure", "policy_version": ADAPTERS["azure"].current_policy_version(), "mock": False,
            "identity": {"tenant_id": TENANT, "subscription_id": SUBSCRIPTION, "client_id": CLIENT,
                         "resource_group": RG, "trust_mode": "web_identity"}}
    return infrastructure_onboarding_callback(factory.post("/api/v1/infrastructures/onboarding/callback/", body, format="json"))


def _operation(infra, operation, params):
    request = factory.post("/api/v1/internal/infrastructures/runtime-operation/",
                           {"infrastructure_id": str(infra.id), "operation": operation, "params": params}, format="json")
    return infrastructure_runtime_operation(request)


def _deploy_params(registry):
    return {"service": "shop-api", "image": f"{registry}/shop-api:3f9a2c1", "port": 8080, "cpu": "0.5", "memory_mib": 1024,
            "max_instances": 3, "env": {"NODE_ENV": "production"}, "secret_env": {}}


# ── keyless onboarding ────────────────────────────────────────────────────────────

def test_keyless_onboarding_signs_in_with_a_verified_client_assertion_and_reads_the_group(cloud):
    infra = _infra()
    _register(cloud, infra)
    response = _onboard(infra)
    assert response.status_code == 202, response.data
    infra.refresh_from_db()
    assert infra.is_cloud_authenticated and infra.provider_credential is None
    token_call = cloud.calls("POST", f"/login/{TENANT}/oauth2/v2.0/token")[0].form
    assert token_call["client_assertion_type"] == "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
    assert token_call["client_id"] == CLIENT and "client_secret" not in token_call
    assert cloud.calls("GET", f"/arm/subscriptions/{SUBSCRIPTION}/resourcegroups/{RG}"), "the group is read before the token is burned"


def test_onboarding_waits_when_the_federated_credential_is_not_there_yet(cloud):
    infra = _infra()
    cloud.app_registration(CLIENT, federated_subject=f"infra:{uuid.uuid4()}")
    response = _onboard(infra)
    assert response.status_code == 409 and response.data["code"] == "federation_pending", response.data
    infra.refresh_from_db()
    assert infra.onboarding_token_used_at is None
    hint = explain_failure(response.data["error"], "azure", "provision")
    assert hint and hint["code"] == "azure_federation_pending", response.data["error"]


def test_onboarding_is_refused_when_the_subscription_does_not_exist(cloud):
    infra = _infra()
    _register(cloud, infra)
    cloud.failures.add("subscription_not_found")
    response = _onboard(infra)
    assert response.status_code == 409, response.data
    assert explain_failure(response.data["error"], "azure")["code"] in ("azure_federation_pending", "azure_subscription_disabled")


def test_the_state_backend_is_created_idempotently_in_the_resource_group(cloud):
    infra = _infra(keyless=True)
    _register(cloud, infra)
    adapter = ADAPTERS["azure"]
    with patch("api.cloud_providers.azure.state_backend.time.sleep", lambda _s: None):
        credentials = adapter.provisioning_credentials(infra)
        assert credentials["ARM_USE_OIDC"] == "true" and "ARM_CLIENT_SECRET" not in credentials
        adapter.ensure_state_backend(infra, credentials)
        adapter.ensure_state_backend(infra, credentials)
    account = adapter.terraform_identity(infra)["state_account"]
    puts = [r.path for r in cloud.calls("PUT")]
    assert puts.count(f"/arm{GROUP}/providers/Microsoft.Storage/storageAccounts/{account}") == 2
    assert f"/arm{GROUP}/providers/Microsoft.Storage/storageAccounts/{account}/blobServices/default/containers/tfstate" in puts
    stored = cloud.resources[f"{GROUP}/providers/Microsoft.Storage/storageAccounts/{account}".lower()]
    assert stored["properties"]["allowSharedKeyAccess"] is False and stored["properties"]["minimumTlsVersion"] == "TLS1_2"


# ── Container Apps runtime operations ─────────────────────────────────────────────

def test_container_apps_deploy_rollback_sleep_wake_logs_metrics_and_domain(cloud):
    from api.models.environment import Environment

    infra = _infra(keyless=True, environment=True)
    _register(cloud, infra)
    environment = Environment.objects.get(infrastructure=infra)
    cloud.resource(RG, "Microsoft.App/managedEnvironments", environment.cluster_arn.rsplit("/", 1)[-1],
                   appLogsConfiguration={"logAnalyticsConfiguration": {"customerId": "ws-1234"}})
    params = _deploy_params(environment.ecr_repository_url)

    deployed = _operation(infra, "deploy", params)
    assert deployed.status_code == 200, deployed.data
    app_id = f"{GROUP}/providers/Microsoft.App/containerApps/shop-api"
    assert deployed.data["service_ref"] == app_id and deployed.data["url"].startswith("https://shop-api.")
    assert deployed.data["url"].endswith(f".{REGION}.azurecontainerapps.io")
    first = deployed.data["revision"]
    put = cloud.calls("PUT", "/containerApps/shop-api")[0]
    assert put.query["api-version"] == "2024-03-01"
    body = put.json
    assert body["tags"]["launchpad-infra"] == str(infra.id)
    assert body["properties"]["configuration"]["registries"][0]["server"] == environment.ecr_repository_url
    assert body["properties"]["template"]["containers"][0]["resources"] == {"cpu": 0.5, "memory": "1Gi"}

    again = _operation(infra, "deploy", {**params, "image": params["image"].replace("3f9a2c1", "4b0c3d2")})
    assert again.data["revision"] != first
    rolled = _operation(infra, "rollback", {"service": "shop-api", "revision": first})
    assert rolled.status_code == 200 and rolled.data["revision"] == first, rolled.data
    assert _operation(infra, "sleep", {"service": "shop-api"}).data == {"state": "SLEEPING"}
    assert cloud.resources[app_id.lower()]["properties"]["runningStatus"] == "Stopped"
    assert _operation(infra, "wake", {"service": "shop-api"}).data == {"state": "RUNNING"}

    cloud.log_rows.append(["2026-12-29T00:00:01Z", "listening on 8080", "shop-api"])
    cloud.log_rows.append(["2026-12-29T00:00:02Z", "someone else", "other-app"])
    logs = _operation(infra, "logs", {"service": "shop-api", "lines": 50})
    assert logs.status_code == 200 and [e["message"] for e in logs.data["entries"]] == ["listening on 8080"]
    assert cloud.calls("POST", "/loganalytics/v1/workspaces/ws-1234/query"), "the workspace comes from the environment"
    assert cloud.calls("POST", "/loganalytics/")[0].bearer != cloud.calls("PUT")[0].bearer, "a Log Analytics token, not the ARM token"

    cloud.metric_points.append({"timeStamp": "2026-12-29T00:05:00Z", "total": 42})
    metrics = _operation(infra, "metrics", {"service": "shop-api", "since": "2026-12-29T00:00:00Z", "until": "2026-12-29T01:00:00Z"})
    assert metrics.data["points"] == [{"timestamp": "2026-12-29T00:05:00Z", "value": 42}]
    domain = _operation(infra, "domain", {"service": "shop-api", "domain": "shop.example.com"})
    assert domain.status_code == 200 and domain.data["verification_id"].startswith("FAKEVERIFY")


@pytest.mark.parametrize("failure, code, hint, body_words", [
    ("subscription_disabled", "ReadOnlyDisabledSubscription", "azure_subscription_disabled", "read only"),
    ("subscription_not_found", "SubscriptionNotFound", "azure_subscription_disabled", "could not be found"),
    ("provider_not_registered", "MissingSubscriptionRegistration", "azure_provider_not_registered", "aka.ms"),
    ("quota", "QuotaExceeded", "azure_quota_exceeded", "approved"),
    ("authorization_failed", "AuthorizationFailed", "azure_authorization_failed", "over scope"),
])
def test_a_subscriptions_failure_becomes_a_named_error_and_a_plain_language_hint(cloud, failure, code, hint, body_words):
    from api.models.environment import Environment

    infra = _infra(keyless=True, environment=True)
    _register(cloud, infra)
    environment = Environment.objects.get(infrastructure=infra)
    cloud.failures.add(failure)
    response = _operation(infra, "deploy", _deploy_params(environment.ecr_repository_url))
    assert response.status_code == 409, response.data
    error = response.data["error"]
    assert code in error and body_words not in error, "the code, never the provider's message"
    explained = explain_failure(error, "azure", "deploy")
    assert explained and explained["code"] == hint, (error, explained)


# ── ACR Tasks builds and AKS access ───────────────────────────────────────────────

def test_acr_tasks_upload_start_status_logs_and_cancel(cloud):
    from api.models.environment import Environment

    infra = _infra(keyless=True, environment=True)
    _register(cloud, infra)
    environment = Environment.objects.get(infrastructure=infra)
    registry = environment.ecr_repository_url.split(".", 1)[0]

    upload = _operation(infra, "build_upload", {})
    assert upload.status_code == 200, upload.data
    assert upload.data["upload_method"] == "PUT" and "sig=" in upload.data["upload_url"]
    put = requests.put(upload.data["upload_url"], data=b"tarball", headers=upload.data["upload_headers"], timeout=5)
    assert put.status_code == 201
    started = _operation(infra, "build_start", {"source": upload.data["source"], "dockerfile": "Dockerfile",
                                                "image_name": "shop-api:3f9a2c1", "timeout_seconds": 1800})
    assert started.status_code == 200 and started.data["build_ref"] in cloud.acr_runs, started.data
    assert cloud.calls("POST", f"/registries/{registry}/scheduleRun")[0].json["type"] == "DockerBuildRequest"
    status = _operation(infra, "build_status", {"build_ref": started.data["build_ref"]})
    assert status.data["state"] == "succeeded" and status.data["digest"].startswith("sha256:")
    logs = _operation(infra, "build_logs", {"build_ref": started.data["build_ref"]})
    assert requests.get(logs.data["log_link"], timeout=5).text.startswith("2026/12/29")
    assert _operation(infra, "build_cancel", {"build_ref": started.data["build_ref"]}).data == {"cancelled": True}


def test_aks_cluster_access_reads_the_user_kubeconfig_and_mints_an_aks_token(cloud):
    from api.models.environment import Environment

    infra = _infra(keyless=True, environment=True, compute="aks")
    _register(cloud, infra)
    environment = Environment.objects.get(infrastructure=infra)
    cloud.resource(RG, "Microsoft.ContainerService/managedClusters", environment.cluster_arn.rsplit("/", 1)[-1],
                   fqdn="lp-aks.hcp.westeurope.azmk8s.io")
    response = infrastructure_cluster_access(
        factory.get("/api/v1/internal/infrastructures/cluster-access/", {"infrastructure_id": str(infra.id)}))
    assert response.status_code == 200, response.data
    assert response.data["endpoint"] == "https://lp-aks.hcp.westeurope.azmk8s.io:443"
    assert base64.b64decode(response.data["ca_data"]) == b"fake-ca"
    scopes = [r.form["scope"] for r in cloud.calls("POST", "/oauth2/v2.0/token")]
    assert "6dae42f8-4368-4678-94ff-3960e28e3630/.default" in scopes, "the AKS server app token is the cluster bearer"


# ── discovery and teardown ────────────────────────────────────────────────────────

def _footprint(cloud, infra):
    name = resource_name(infra.id)
    tags = {"launchpad-infra": str(infra.id), "launchpad-managed": "true"}
    cloud.resource(RG, "Microsoft.Network/virtualNetworks", f"{name}-vnet", tags=tags,
                   addressSpace={"addressPrefixes": ["10.1.0.0/16"]},
                   subnets=[{"id": f"{GROUP}/providers/Microsoft.Network/virtualNetworks/{name}-vnet/subnets/workloads",
                             "name": "workloads", "properties": {"addressPrefix": "10.1.1.0/24"}}])
    cloud.resource(RG, "Microsoft.Network/publicIPAddresses", f"{name}-ip", tags=tags, ipAddress="20.1.2.3",
                   publicIPAllocationMethod="Static")
    cloud.resource(RG, "Microsoft.App/managedEnvironments", f"{name}-env", tags=tags, defaultDomain="happyhill.westeurope.azurecontainerapps.io")
    cloud.resource(RG, "Microsoft.App/containerApps", "web", tags=tags, latestRevisionName="web--rev1",
                   managedEnvironmentId=f"{GROUP}/providers/Microsoft.App/managedEnvironments/{name}-env",
                   configuration={"ingress": {"fqdn": "web.happyhill.westeurope.azurecontainerapps.io", "external": True}})
    cloud.resource(RG, "Microsoft.DBforPostgreSQL/flexibleServers", "lp-db1", tags=tags, version="16", state="Ready",
                   fullyQualifiedDomainName="lp-db1.postgres.database.azure.com")
    cloud.resource(RG, "Microsoft.ContainerRegistry/registries", f"lp{uuid.uuid4().hex[:12]}", tags=tags)
    cloud.resource(RG, "Microsoft.KeyVault/vaults", f"{name}-kv", tags=tags)
    cloud.resource(RG, "Microsoft.Network/virtualNetworks", "customer-vnet", tags={"owner": "customer"},
                   addressSpace={"addressPrefixes": ["10.9.0.0/16"]}, subnets=[])
    account = ADAPTERS["azure"].terraform_identity(infra)["state_account"]
    cloud.resource(RG, "Microsoft.Storage/storageAccounts", account, tags={})
    return name


def test_discovery_reads_the_resource_group_with_pinned_api_versions(cloud):
    infra = _infra(keyless=True, environment=True)
    _register(cloud, infra)
    name = _footprint(cloud, infra)
    adapter = ADAPTERS["azure"]
    inventory = adapter.discovery_port().discover(infra, adapter.discovery_credentials(infra), d.DiscoveryScope(regions=(REGION,)))
    items = {(i.kind, i.name) for s in inventory.sections for i in s.items}
    assert ("microsoft.network/virtualnetworks", f"{name}-vnet") in items and ("microsoft.network/virtualnetworks", "customer-vnet") in items
    assert ("microsoft.app/containerapps", "web") in items and ("microsoft.dbforpostgresql/flexibleservers", "lp-db1") in items
    bad = [(s.category, a.status, a.message) for s in inventory.sections for a in s.access if a.status != d.ACCESS_OK]
    assert not bad, bad
    arm = [r for r in cloud.requests if r.path.startswith("/arm/")]
    assert all(r.method == "GET" and r.query.get("api-version") for r in arm), "read-only, every call versioned"
    web = next(i for s in inventory.sections for i in s.items if i.name == "web")
    assert web.launchpad_managed and web.launchpad_infra_id == str(infra.id)


def test_an_unregistered_provider_becomes_an_unsupported_section(cloud):
    infra = _infra(keyless=True, environment=True)
    _register(cloud, infra)
    _footprint(cloud, infra)
    cloud.registered_providers.discard("Microsoft.Cache")
    adapter = ADAPTERS["azure"]
    inventory = adapter.discovery_port().discover(infra, adapter.discovery_credentials(infra), d.DiscoveryScope(regions=(REGION,)))
    statuses = {a.status for a in inventory.section(d.DATABASES).access}
    assert d.ACCESS_UNSUPPORTED in statuses and inventory.section(d.NETWORKS).items


def test_teardown_sweeps_the_tagged_footprint_in_order_and_verifies_clean(cloud):
    infra = _infra(keyless=True, environment=True)
    _register(cloud, infra)
    name = _footprint(cloud, infra)
    adapter = ADAPTERS["azure"]
    port = adapter.teardown(infra)
    assert type(port).__name__ == "AzureTeardown"
    ctx = TeardownContext(infra=infra)
    found = {(r.kind, r.name) for r in port.inventory(ctx)}
    assert ("azure:Microsoft.App/containerApps", "web") in found and ("azure:Microsoft.Network/virtualNetworks", f"{name}-vnet") in found
    assert ("azure:Microsoft.Network/virtualNetworks", "customer-vnet") not in found, "untagged customer resources stay"
    assert not cloud.deleted
    with patch("api.cloud_providers.rest_teardown.RETRY_AFTER_SECONDS", 0):
        outcomes = port.sweep(ctx)
    assert {o.status for o in outcomes} <= {"deleted", "retained"}, [(o.name, o.status, o.reason) for o in outcomes]
    order = [t.lower() for t, _ in cloud.deleted]
    assert order.index("microsoft.app/containerapps") < order.index("microsoft.app/managedenvironments") < order.index("microsoft.network/virtualnetworks")
    assert order[-1] == "microsoft.storage/storageaccounts", "the state account goes last"
    assert f"{GROUP}/providers/Microsoft.Network/virtualNetworks/customer-vnet".lower() in cloud.resources
    report = port.verify(ctx)
    assert report.launchpad_done, report.to_dict()
    assert {r.status for r in report.leftovers} <= {"manual", "retained"}


def test_a_disabled_subscription_leaves_everything_present_and_asks_for_a_hint(cloud):
    from api.cloud_providers.teardown import TeardownUnavailable

    infra = _infra(keyless=True, environment=True)
    _register(cloud, infra)
    _footprint(cloud, infra)
    cloud.failures.add("subscription_disabled")
    port = ADAPTERS["azure"].teardown(infra)
    report = port.verify(TeardownContext(infra=infra))
    assert report.unchecked_scopes and not report.ok, report.to_dict()
    assert explain_failure(" ".join(report.unchecked_scopes), "azure")["code"] == "azure_subscription_disabled"
    assert not isinstance(port, TeardownUnavailable)
