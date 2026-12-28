"""The real Google Cloud adapter, end to end over HTTP, against a fake Google control plane
(deployment-services/fakecloud/gcp.py) reached through CLOUD_API_ENDPOINT_URL_GCP: keyless onboarding
(the token Launchpad signs is verified the way STS verifies it), the Cloud Run runtime operations the
broker serves application-service, in-account Cloud Build operations, discovery, teardown and the
leftovers verifier, and the failure answers a real project gives (billing off, API disabled, quota,
permission denied) turned into plain-language hints.

What this proves: Launchpad's side of every request and response, with real tokens and real HTTP.
What it cannot prove: that Google accepts these exact bodies. Mark: fakecloud (CI job test-fakecloud)."""
import base64
import json
import os
import sys
import types
import uuid
from unittest.mock import MagicMock, patch

import pytest
import requests
from api.cloud_providers import discovery as d
from api.cloud_providers.gcp import federation, policy_data
from api.cloud_providers.registry import ADAPTERS
from api.cloud_providers.teardown import TeardownContext
from api.services import oidc_issuer
from api.tests.test_oidc_issuer import _pem
from api.views.infrastructure import infrastructure_onboarding_callback
from api.views.infrastructure_internal import infrastructure_runtime_operation
from fakecloud.gcp import FakeGcp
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
PROJECT = "acme-prod-123"
NUMBER = "123456789012"
REGION = "us-central1"
DEPLOYER = f"launchpad-deployer@{PROJECT}.iam.gserviceaccount.com"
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
    # Production mode: nothing is simulated (teardown, credential keys, mock-script refusals all see MODE=prod).
    _production_mode(monkeypatch)
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("LAUNCHPAD_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("LAUNCHPAD_OIDC_SIGNING_KEYS", seal(SIGNING_PEM, _credential_keys(), aad=oidc_issuer.SIGNING_KEY_AAD))
    oidc_issuer._load_keys.cache_clear()
    federation.CACHE.clear()
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"gcp"})
    settings.DEMO_MODE = False

    fake = FakeGcp(project_id=PROJECT, project_number=NUMBER, issuer=ISSUER, jwks_provider=oidc_issuer.jwks)
    fake.service_accounts.add(DEPLOYER)
    fake.buckets[policy_data.state_bucket(PROJECT)] = NUMBER
    fake.buckets[policy_data.build_bucket(PROJECT)] = NUMBER
    fake.start()
    monkeypatch.setenv("CLOUD_API_ENDPOINT_URL_GCP", fake.url)
    try:
        yield fake
    finally:
        fake.stop()
        oidc_issuer._load_keys.cache_clear()
        federation.CACHE.clear()
        if previous is not None:
            sys.modules["api.services.infra_queue"] = previous
        else:
            sys.modules.pop("api.services.infra_queue", None)


def _infra(*, compute="cloud_run", keyless=False, environment=False):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name=f"i-{uuid.uuid4().hex[:6]}", cloud_provider="gcp", compute_type=compute,
        max_cpu=4, max_memory=8, code=PROJECT, region=REGION, organization_id=uuid.uuid4(),
    )
    if keyless:
        Infrastructure.objects.filter(id=infra.id).update(
            is_cloud_authenticated=True, provider_identity=_identity(infra),
            policy_version=ADAPTERS["gcp"].current_policy_version())
        infra.refresh_from_db()
    if environment:
        from api.cloud_providers.terraform_layout import resource_name

        name = resource_name(infra.id)
        Environment.objects.create(
            infrastructure=infra, status="ACTIVE", vpc_id=f"projects/{PROJECT}/global/networks/{name}-vpc",
            cluster_arn=f"projects/{PROJECT}/locations/{REGION}", build_project=PROJECT,
            build_source_bucket=policy_data.build_bucket(PROJECT),
            ecr_repository_url=f"{REGION}-docker.pkg.dev/{PROJECT}/{name}",
        )
    return infra


def _identity(infra):
    return {
        "project_id": PROJECT, "project_number": NUMBER, "service_account_email": DEPLOYER,
        "trust_mode": "web_identity", "workload_identity_provider": federation.provider_name(NUMBER, infra.id),
        "state_bucket": policy_data.state_bucket(PROJECT),
    }


def _onboard(infra):
    body = {"infra_id": str(infra.id), "onboarding_token": infra.issue_onboarding_token(), "account_id": PROJECT,
            "provider": "gcp", "identity": _identity(infra), "policy_version": policy_data.current_version(), "mock": False}
    return infrastructure_onboarding_callback(
        factory.post("/api/v1/infrastructures/onboarding/callback/", body, format="json"))


def _operation(infra, operation, params):
    request = factory.post("/api/v1/internal/infrastructures/runtime-operation/",
                           {"infrastructure_id": str(infra.id), "operation": operation, "params": params}, format="json")
    return infrastructure_runtime_operation(request)


DEPLOY = {"service": "shop-api", "image": f"{REGION}-docker.pkg.dev/{PROJECT}/lp-repo/shop-api:3f9a2c1", "port": 8080,
          "cpu": "0.5", "memory_mib": 1024, "max_instances": 3, "env": {"NODE_ENV": "production"}, "secret_env": {}}


# ── onboarding and keyless trust ─────────────────────────────────────────────────

def test_keyless_onboarding_exchanges_a_real_token_through_the_pool_and_checks_the_bucket(cloud):
    infra = _infra()
    cloud.pool_provider(infra.id)
    response = _onboard(infra)
    assert response.status_code == 202, response.data
    infra.refresh_from_db()
    assert infra.is_cloud_authenticated and infra.onboarding_token_used_at is not None
    assert infra.provider_identity["trust_mode"] == "web_identity" and infra.provider_credential is None

    paths = [(r.method, r.path) for r in cloud.requests]
    assert paths[0] == ("POST", "/sts/v1/token"), "the exchange comes first"
    assert ("POST", f"/iamcredentials/v1/projects/-/serviceAccounts/{DEPLOYER}:generateAccessToken") in paths
    assert ("GET", f"/iam/v1/projects/{NUMBER}/locations/global/workloadIdentityPools/launchpad/providers") in paths
    assert ("GET", f"/storage/storage/v1/b/{policy_data.state_bucket(PROJECT)}") in paths
    sts = cloud.calls("POST", "/sts/v1/token")[0].json
    assert sts["audience"] == federation.audience(NUMBER, infra.id)
    assert list(cloud.federated_tokens.values()) == [f"infra:{infra.id}"], "STS saw this infrastructure's subject"


def test_onboarding_is_refused_when_the_provider_pins_another_infrastructure(cloud):
    infra, other = _infra(), _infra()
    cloud.pool_provider(infra.id, condition=f"assertion.sub == 'infra:{other.id}'")
    response = _onboard(infra)
    assert response.status_code == 409 and response.data["code"] == "federation_pending", response.data
    infra.refresh_from_db()
    assert infra.onboarding_token_used_at is None, "the token is not burned on a failed exchange"


def test_onboarding_refuses_a_pool_with_a_broad_provider(cloud):
    infra = _infra()
    cloud.pool_provider(infra.id)
    cloud.pool_provider(uuid.uuid4(), condition="true")
    response = _onboard(infra)
    assert response.status_code == 409 and "refuses this workload identity pool" in response.data["error"]


def test_onboarding_refuses_a_state_bucket_owned_by_another_project(cloud):
    infra = _infra()
    cloud.pool_provider(infra.id)
    cloud.buckets[policy_data.state_bucket(PROJECT)] = "999999999999"
    response = _onboard(infra)
    assert response.status_code == 409 and response.data["code"] == "state_bucket_unverified"


def test_a_token_minted_for_another_audience_is_rejected_by_sts(cloud):
    infra = _infra(keyless=True)
    cloud.pool_provider(infra.id)
    minted = oidc_issuer.mint(f"infra:{infra.id}", "sts.amazonaws.com")
    response = requests.post(f"{cloud.url}/sts/v1/token", json={
        "grantType": federation.TOKEN_EXCHANGE_GRANT, "audience": federation.audience(NUMBER, infra.id),
        "scope": federation.CLOUD_PLATFORM_SCOPE, "requestedTokenType": federation.ACCESS_TOKEN_TYPE,
        "subjectToken": minted.token, "subjectTokenType": federation.JWT_TOKEN_TYPE}, timeout=5)
    assert response.status_code == 400 and response.json()["error"] == "invalid_grant"


# ── Cloud Run runtime operations through the broker ───────────────────────────────

def test_cloud_run_deploy_rollback_sleep_wake_logs_metrics_and_domain(cloud):
    infra = _infra(keyless=True, environment=True)
    cloud.pool_provider(infra.id)

    deployed = _operation(infra, "deploy", DEPLOY)
    assert deployed.status_code == 200, deployed.data
    service_name = f"projects/{PROJECT}/locations/{REGION}/services/shop-api"
    assert deployed.data["service_ref"] == service_name
    assert deployed.data["url"] == cloud.run_services[service_name]["uri"]
    first_revision = deployed.data["revision"]
    patch_body = cloud.calls("PATCH", "/run/v2/")[0].json
    assert patch_body["labels"]["launchpad-infra"] == str(infra.id)
    assert patch_body["template"]["containers"][0]["image"] == DEPLOY["image"]
    assert cloud.calls("POST", ":setIamPolicy")[0].json["policy"]["bindings"][0]["members"] == ["allUsers"]

    again = _operation(infra, "deploy", {**DEPLOY, "image": DEPLOY["image"].replace("3f9a2c1", "4b0c3d2")})
    assert again.status_code == 200 and again.data["revision"] != first_revision
    rolled = _operation(infra, "rollback", {"service": "shop-api", "revision": first_revision.rsplit("/", 1)[-1]})
    assert rolled.status_code == 200, rolled.data
    assert rolled.data["revision"] == first_revision.rsplit("/", 1)[-1]
    assert cloud.run_services[service_name]["traffic"][0]["percent"] == 100

    assert _operation(infra, "sleep", {"service": "shop-api"}).data == {"state": "SLEEPING"}
    assert cloud.run_services[service_name]["scaling"] == {"scalingMode": "MANUAL", "manualInstanceCount": 0}
    assert _operation(infra, "wake", {"service": "shop-api"}).data == {"state": "RUNNING"}

    cloud.log_entries.append({"timestamp": "2026-12-29T00:00:01Z", "textPayload": "listening on 8080",
                              "labels": {"service_name": "shop-api"}})
    cloud.log_entries.append({"timestamp": "2026-12-29T00:00:02Z", "textPayload": "other service",
                              "labels": {"service_name": "not-ours"}})
    logs = _operation(infra, "logs", {"service": "shop-api", "lines": 50})
    assert logs.status_code == 200 and [e["message"] for e in logs.data["entries"]] == ["listening on 8080"]

    cloud.time_series.append({"interval": {"endTime": "2026-12-29T00:05:00Z"}, "value": {"int64Value": "42"}})
    metrics = _operation(infra, "metrics", {"service": "shop-api", "since": "2026-12-29T00:00:00Z", "until": "2026-12-29T01:00:00Z"})
    assert metrics.data["points"] == [{"timestamp": "2026-12-29T00:05:00Z", "value": "42"}]

    domain = _operation(infra, "domain", {"service": "shop-api", "domain": "shop.example.com"})
    assert domain.status_code == 200 and domain.data["records"][0]["type"] == "CNAME"
    assert cloud.calls("POST", "/run_regional/")[0].path.endswith(f"/namespaces/{PROJECT}/domainmappings")
    assert all(r.bearer and r.bearer.startswith("ya29.deployer-") for r in cloud.calls(path_contains="/run/v2/")), \
        "every Cloud Run call bears the impersonated deployer token"


@pytest.mark.parametrize("failure, code, hint, body_words", [
    ("billing_disabled", "BILLING_DISABLED", "gcp_billing_disabled", "Billing account"),
    ("service_disabled", "SERVICE_DISABLED", "gcp_api_disabled", "has not been used"),
    ("quota", "RATE_LIMIT_EXCEEDED", "gcp_quota_exceeded", "Quota exceeded"),
    ("permission_denied", "IAM_PERMISSION_DENIED", "gcp_permission_denied", "denied on resource"),
])
def test_a_projects_failure_becomes_a_named_error_and_a_plain_language_hint(cloud, failure, code, hint, body_words):
    infra = _infra(keyless=True, environment=True)
    cloud.pool_provider(infra.id)
    cloud.failures.add(failure)
    response = _operation(infra, "deploy", DEPLOY)
    assert response.status_code == 409, response.data
    error = response.data["error"]
    assert code in error and body_words not in error, "the reason, not the provider's message body"
    explained = explain_failure(error, "gcp", "deploy")
    assert explained and explained["code"] == hint, (error, explained)


# ── in-account builds (Cloud Build) ───────────────────────────────────────────────

def test_cloud_build_upload_start_status_logs_and_cancel(cloud):
    infra = _infra(keyless=True, environment=True)
    cloud.pool_provider(infra.id)
    build_id = uuid.uuid4().hex[:12]

    upload = _operation(infra, "build_upload", {"build_id": build_id})
    assert upload.status_code == 200, upload.data
    assert upload.data["upload_bearer"].startswith("ya29.downscoped-"), "application-service never gets the deployer token"
    downscope = cloud.calls("POST", "/sts/v1/token")[-1].form
    assert downscope["grant_type"] == "urn:ietf:params:oauth:grant-type:token-exchange"
    assert json.loads(downscope["options"])["accessBoundary"]["accessBoundaryRules"][0]["availablePermissions"] == ["inRole:roles/storage.objectCreator"]
    # What application-service's BrokeredBuilder does with the answer:
    put = requests.request(upload.data["upload_method"], upload.data["upload_url"], data=b"tarball",
                           headers={**upload.data["upload_headers"], "Authorization": f"Bearer {upload.data['upload_bearer']}"}, timeout=5)
    assert put.status_code == 200
    assert (policy_data.build_bucket(PROJECT), upload.data["source"]) in cloud.objects

    started = _operation(infra, "build_start", {"source": upload.data["source"], "dockerfile": "Dockerfile",
                                                "image": f"{REGION}-docker.pkg.dev/{PROJECT}/lp-repo/shop-api:3f9a2c1",
                                                "timeout_seconds": 1800})
    assert started.status_code == 200 and started.data["build_ref"] in cloud.builds
    body = cloud.calls("POST", "/cloudbuild/")[0].json
    assert body["serviceAccount"].endswith(f"/serviceAccounts/launchpad-builder@{PROJECT}.iam.gserviceaccount.com")
    status = _operation(infra, "build_status", {"build_ref": started.data["build_ref"]})
    assert status.data["state"] == "succeeded" and status.data["digest"].startswith("sha256:")
    logs = _operation(infra, "build_logs", {"build_ref": started.data["build_ref"], "lines": 100})
    assert "building" in logs.data["entries"][0]["message"]
    assert _operation(infra, "build_cancel", {"build_ref": started.data["build_ref"]}).data == {"cancelled": True}
    assert cloud.builds[started.data["build_ref"]]["status"] == "CANCELLED"


# ── discovery and teardown ────────────────────────────────────────────────────────

def _footprint(cloud, infra):
    """What Terraform and a deploy would have left in the project, labelled for this infrastructure."""
    from api.cloud_providers.terraform_layout import resource_name

    name = resource_name(infra.id)
    labels = {"launchpad-infra": str(infra.id), "launchpad-managed": "true"}
    compute = f"/compute/compute/v1/projects/{PROJECT}"
    net = f"{compute}/global/networks/{name}-vpc"
    cloud.add_item(f"{compute}/global/networks", net, {
        "name": f"{name}-vpc", "selfLink": f"{cloud.url}{net}", "autoCreateSubnetworks": False,
        "subnetworks": [f"{cloud.url}{compute}/regions/{REGION}/subnetworks/{name}-workloads"],
        "peerings": [{"name": "servicenetworking-googleapis-com"}]})
    cloud.add_item(f"{compute}/global/networks", f"{compute}/global/networks/default",
                   {"name": "default", "selfLink": f"{cloud.url}{compute}/global/networks/default", "autoCreateSubnetworks": True})
    subnet = f"{compute}/regions/{REGION}/subnetworks/{name}-workloads"
    cloud.add_item(f"{compute}/regions/{REGION}/subnetworks", subnet, {
        "name": f"{name}-workloads", "selfLink": f"{cloud.url}{subnet}", "region": f"{cloud.url}{compute}/regions/{REGION}",
        "network": f"{cloud.url}{net}", "ipCidrRange": "10.10.0.0/20"})
    address = f"{compute}/regions/{REGION}/addresses/{name}-ingress"
    cloud.add_item(f"{compute}/regions/{REGION}/addresses", address, {
        "name": f"{name}-ingress", "selfLink": f"{cloud.url}{address}", "region": f"{cloud.url}{compute}/regions/{REGION}",
        "address": "34.1.2.3", "status": "RESERVED", "addressType": "EXTERNAL"})
    cloud.add_item(f"{compute}/global/firewalls", f"{compute}/global/firewalls/{name}-allow-health",
                   {"name": f"{name}-allow-health", "selfLink": f"{cloud.url}{compute}/global/firewalls/{name}-allow-health",
                    "network": f"{cloud.url}{net}", "direction": "INGRESS", "allowed": [{"IPProtocol": "tcp", "ports": ["8080"]}],
                    "sourceRanges": ["130.211.0.0/22"]})
    cloud.add_item(f"/container/v1/projects/{PROJECT}/locations/{REGION}/clusters",
                   f"/container/v1/projects/{PROJECT}/locations/{REGION}/clusters/{name}",
                   {"name": name, "location": REGION, "status": "RUNNING", "currentMasterVersion": "1.31", "autopilot": {"enabled": True},
                    "resourceLabels": labels, "endpoint": "35.1.1.1", "masterAuth": {"clusterCaCertificate": "Q0E="}}, key="clusters")
    sql = f"/sqladmin/v1/projects/{PROJECT}/instances"
    cloud.add_item(sql, f"{sql}/lp-db1", {"name": "lp-db1", "region": REGION, "state": "RUNNABLE", "databaseVersion": "POSTGRES_16",
                                          "settings": {"userLabels": labels, "tier": "db-f1-micro"}})
    redis = f"/redis/v1/projects/{PROJECT}/locations/{REGION}/instances"
    cloud.add_item(redis, f"{redis}/lp-cache", {"name": f"projects/{PROJECT}/locations/{REGION}/instances/lp-cache", "state": "READY",
                                                 "labels": labels, "memorySizeGb": 1, "tier": "BASIC"}, key="instances")
    repos = f"/artifactregistry/v1/projects/{PROJECT}/locations/{REGION}/repositories"
    cloud.add_item(repos, f"{repos}/{name}", {"name": f"projects/{PROJECT}/locations/{REGION}/repositories/{name}", "labels": labels},
                   key="repositories")
    secrets = f"/secretmanager/v1/projects/{PROJECT}/secrets"
    cloud.add_item(secrets, f"{secrets}/lp-db1-credentials", {"name": f"projects/{PROJECT}/secrets/lp-db1-credentials", "labels": labels},
                   key="secrets")
    cloud.objects[(policy_data.state_bucket(PROJECT), f"infra/{infra.id}/default.tfstate")] = {"generation": 7, "data": b"{}"}
    return name


def test_discovery_reads_every_section_with_the_deployer_token(cloud):
    infra = _infra(keyless=True, environment=True)
    cloud.pool_provider(infra.id)
    name = _footprint(cloud, infra)
    cloud.run_services[f"projects/{PROJECT}/locations/{REGION}/services/web"] = {
        "name": f"projects/{PROJECT}/locations/{REGION}/services/web", "uri": "https://web-abc-uc.a.run.app",
        "labels": {"launchpad-infra": str(infra.id)}, "terminalCondition": {"state": "CONDITION_SUCCEEDED"},
        "latestReadyRevision": "web-00001-aaa"}
    cloud.add_item(f"/run/v2/projects/{PROJECT}/locations/{REGION}/services", f"/run/v2/projects/{PROJECT}/locations/{REGION}/services/web",
                   cloud.run_services[f"projects/{PROJECT}/locations/{REGION}/services/web"], key="services")
    adapter = ADAPTERS["gcp"]
    inventory = adapter.discovery_port().discover(infra, adapter.discovery_credentials(infra), d.DiscoveryScope(regions=(REGION,)))
    items = {(item.kind, item.name) for section in inventory.sections for item in section.items}
    assert {("compute.network", f"{name}-vpc"), ("compute.network", "default"), ("container.cluster", name),
            ("run.service", "web"), ("sql.instance", "lp-db1"), ("redis.instance", "lp-cache")} <= items, items
    assert all(a.status == d.ACCESS_OK for section in inventory.sections for a in section.access), inventory.to_dict()
    assert all(r.method == "GET" for r in cloud.requests if r.path.startswith(("/compute/", "/container/", "/run/", "/sqladmin/", "/redis/")))
    assert {r.path.split("/")[1] for r in cloud.requests} >= {"compute", "container", "run", "sqladmin", "redis"}
    run_item = next(i for s in inventory.sections for i in s.items if i.kind == "run.service")
    assert run_item.launchpad_managed and run_item.launchpad_infra_id == str(infra.id)


def test_a_disabled_api_becomes_an_unsupported_section_not_a_failed_run(cloud):
    infra = _infra(keyless=True, environment=True)
    cloud.pool_provider(infra.id)
    _footprint(cloud, infra)
    cloud.enabled_apis.discard("sqladmin.googleapis.com")
    adapter = ADAPTERS["gcp"]
    inventory = adapter.discovery_port().discover(infra, adapter.discovery_credentials(infra), d.DiscoveryScope(regions=(REGION,)))
    databases = inventory.section(d.DATABASES)
    assert any(a.status == d.ACCESS_UNSUPPORTED for a in databases.access), databases.access
    assert inventory.section(d.NETWORKS).items, "the other sections still fill"


def test_teardown_inventories_sweeps_and_verifies_clean_over_http(cloud):
    infra = _infra(keyless=True, environment=True)
    cloud.pool_provider(infra.id)
    name = _footprint(cloud, infra)
    adapter = ADAPTERS["gcp"]
    port = adapter.teardown(infra)
    assert type(port).__name__ == "GcpTeardown"
    ctx = TeardownContext(infra=infra)

    found = {(r.kind, r.name) for r in port.inventory(ctx)}
    assert ("gcp:compute.network", f"{name}-vpc") in found and ("gcp:sql.instance", "lp-db1") in found
    assert ("gcp:storage.objects", f"gs://{policy_data.state_bucket(PROJECT)}/infra/{infra.id}/default.tfstate#7") in found
    assert ("gcp:compute.network", "default") not in found, "only this infrastructure's footprint"
    assert not cloud.deleted, "inventory never mutates"

    with patch("api.cloud_providers.rest_teardown.RETRY_AFTER_SECONDS", 0):
        outcomes = port.sweep(ctx)
    assert {o.status for o in outcomes} == {"deleted"}, [(o.name, o.status, o.reason) for o in outcomes]
    kinds = [kind for kind, _ in cloud.deleted]
    assert kinds[-1] == "storage.object" and kinds.count("storage.object") == 1, "the state object goes last"
    assert not any(path.endswith("/networks/default") for _, path in cloud.deleted)
    report = port.verify(ctx)
    assert report.launchpad_done and not report.blocking_launchpad, report.to_dict()
    manual = {r.kind for r in report.leftovers}
    assert manual <= {"gcp:iam.workloadIdentityPoolProvider", "gcp:iam.impersonationBinding", "gcp:iam.workloadIdentityPool",
                      "gcp:iam.serviceAccount", "gcp:iam.customRole", "gcp:storage.bucket"}
    assert all(r.status == "manual" for r in report.leftovers), "only the access objects Launchpad cannot remove remain"


def test_a_denied_delete_is_reported_as_access_required(cloud):
    from api.cloud_providers.teardown import AccessRequired

    infra = _infra(keyless=True, environment=True)
    cloud.pool_provider(infra.id)
    _footprint(cloud, infra)
    cloud.failures.add("permission_denied")
    port = ADAPTERS["gcp"].teardown(infra)
    with pytest.raises(AccessRequired):
        port.sweep(TeardownContext(infra=infra))
    assert port.verify(TeardownContext(infra=infra)).blocking_launchpad, "nothing was deleted, so nothing is clean"
