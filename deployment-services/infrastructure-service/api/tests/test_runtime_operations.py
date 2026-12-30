"""Serverless-container runtime operations broker (Cloud Run, Container Apps). Mock-verified:
every provider call is faked. Goldens pin, per provider and operation, the exact requests the
templates render and the normalized result a canned provider response turns into.
Regenerate deliberately: LAUNCHPAD_UPDATE_GOLDEN=1 python -m pytest api/tests/test_runtime_operations.py
"""
import base64
import json
import os
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from api.cloud_providers import runtime_operations as ro
from api.cloud_providers.registry import ADAPTERS
from api.views.infrastructure_internal import infrastructure_runtime_operation
from rest_framework.test import APIRequestFactory

pytestmark = pytest.mark.django_db
factory = APIRequestFactory()
GOLDEN_DIR = Path(__file__).resolve().parent / "golden" / "runtime_ops"
INFRA_ID = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
PROJECT = "acme-prod-123"
SUBSCRIPTION = "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"
RG = "launchpad-acme"
TENANT = "11111111-2222-4333-8444-555555555555"
CLIENT = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
SECRET = "azure-client-secret-never-logged-~42"
ENV_ID = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{RG}/providers/Microsoft.App/managedEnvironments/lp-b02f4af344f8-env"

PARAMS = {
    "service": "shop-api",
    "image": "{registry}/shop-api:3f9a2c1",
    "port": 8080,
    "cpu": "0.5",
    "memory_mib": 1024,
    "max_instances": 3,
    "env": {"NODE_ENV": "production", "GREETING": "hello"},
    "secret_env": {"DATABASE_URL": "{secret}"},
    "args": ["node", "a b.js"],
    "revision": "{revision}",
    "domain": "shop.example.com",
    "lines": 50,
    "since": "2026-12-10T00:00:00Z",
    "until": "2026-12-10T01:00:00Z",
    "build_id": "0193a6f2-build-7d11",
    "build_ref": "{build_ref}",
    "source": "{source}",
    "dockerfile": "Dockerfile",
    "image_name": "shop-api:3f9a2c1",
    "timeout_seconds": 1800,
}
SETUP = {
    "gcp": {
        "registry": f"us-central1-docker.pkg.dev/{PROJECT}/lp-b02f4af344f8",
        "secret": f"projects/{PROJECT}/secrets/lp-db-credentials",
        "revision": "shop-api-00002-abc",
        "build_ref": "6f0b6d0e-5c1a-4b2e-9f3d-1a2b3c4d5e6f",
        "source": "build-src/0193a6f2-build-7d11.tar.gz",
    },
    "azure": {
        "registry": "lpb02f4af344f8.azurecr.io",
        "secret": "https://lp-b02f4af344f8-kv.vault.azure.net/secrets/lp-db-credentials",
        "revision": "shop-api--rev2",
        "build_ref": "ca1",
        "source": "source/202612100000/x.tar.gz",
    },
}

GCP_SERVICE = {
    "name": f"projects/{PROJECT}/locations/us-central1/services/shop-api",
    "uri": "https://shop-api-x7k2p9q4ma-uc.a.run.app",
    "latestReadyRevision": f"projects/{PROJECT}/locations/us-central1/services/shop-api/revisions/shop-api-00003-xyz",
    "traffic": [{"revision": "shop-api-00002-abc", "percent": 100}],
}
GCP_OP = {"name": f"projects/{PROJECT}/locations/us-central1/operations/op-1"}
AZ_APP = {
    "id": f"/subscriptions/{SUBSCRIPTION}/resourceGroups/{RG}/providers/Microsoft.App/containerApps/shop-api",
    "properties": {
        "provisioningState": "Succeeded",
        "latestRevisionName": "shop-api--rev3",
        "configuration": {"ingress": {
            "fqdn": "shop-api.happyhill-1a2b3c4d.westeurope.azurecontainerapps.io",
            "traffic": [{"revisionName": "shop-api--rev2", "weight": 100}],
        }},
        "customDomainVerificationId": "ABCDEF0123456789",
    },
}
AZ_PENDING = {**AZ_APP, "properties": {**AZ_APP["properties"], "provisioningState": "InProgress"}}

CANNED = {
    ("gcp", "deploy"): [(200, GCP_OP), (200, {"done": False}), (200, {"done": True, "response": GCP_SERVICE}), (200, {})],
    ("gcp", "rollback"): [(200, GCP_OP), (200, {"done": True, "response": GCP_SERVICE})],
    ("gcp", "sleep"): [(200, GCP_OP)],
    ("gcp", "wake"): [(200, GCP_OP)],
    ("gcp", "logs"): [(200, {"entries": [
        {"timestamp": "2026-12-10T00:00:02Z", "textPayload": "listening on :8080"},
        {"timestamp": "2026-12-10T00:00:01Z", "textPayload": "starting"},
    ]})],
    ("gcp", "metrics"): [(200, {"timeSeries": [{"points": [
        {"interval": {"endTime": "2026-12-10T00:05:00Z"}, "value": {"int64Value": "42"}},
    ]}]})],
    ("gcp", "domain"): [(200, {"status": {"resourceRecords": [
        {"type": "CNAME", "name": "shop", "rrdata": "ghs.googlehosted.com."},
    ]}})],
    ("azure", "deploy"): [(201, AZ_PENDING), (200, AZ_PENDING), (200, AZ_APP)],
    ("azure", "rollback"): [(202, {}), (200, AZ_APP)],
    ("azure", "sleep"): [(202, {})],
    ("azure", "wake"): [(202, {})],
    ("azure", "logs"): [
        (200, {"properties": {"appLogsConfiguration": {"logAnalyticsConfiguration": {
            "customerId": "5c1f6d2e-0b9a-4c3d-8e7f-a1b2c3d4e5f6"}}}}),
        (200, {"tables": [{"rows": [["2026-12-10T00:00:02Z", "listening on :8080"]]}]}),
    ],
    ("azure", "metrics"): [(200, {"value": [{"timeseries": [{"data": [
        {"timeStamp": "2026-12-10T00:05:00Z", "total": 42.0}]}]}]})],
    ("azure", "domain"): [(200, AZ_APP)],
    ("azure", "registry_login"): [(200, {"refresh_token": "fake"})],
    ("gcp", "build_upload"): [(200, {"access_token": "downscoped-token", "token_type": "Bearer"})],
    ("gcp", "build_start"): [(200, {"name": "operations/build/x", "metadata": {"build": {"id": "6f0b6d0e-5c1a-4b2e-9f3d-1a2b3c4d5e6f"}}})],
    ("gcp", "build_status"): [(200, {"status": "SUCCESS", "results": {"images": [{"digest": "sha256:" + "ab" * 32}]}})],
    ("gcp", "build_logs"): [(200, {"entries": [{"timestamp": "2026-12-10T00:00:01Z", "textPayload": "Step 1/4 : FROM node"}]})],
    ("gcp", "build_cancel"): [(200, {})],
    ("azure", "build_upload"): [(200, {"uploadUrl": "https://acr.blob.core.windows.net/source/x.tar.gz?sig=s", "relativePath": "source/202612100000/x.tar.gz"})],
    ("azure", "build_start"): [(200, {"properties": {"runId": "ca1", "status": "Queued"}})],
    ("azure", "build_status"): [(200, {"properties": {"status": "Failed", "outputImages": []}})],
    ("azure", "build_logs"): [(200, {"logLink": "https://acr.blob.core.windows.net/logs/ca1.log?sig=s"})],
    ("azure", "build_cancel"): [(202, {})],
}


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def request(self, method, url, params=None, json=None, data=None, headers=None, timeout=None):
        self.requests.append({"method": method, "url": url, "query": params, "body": json, "form": data,
                              "authorization": (headers or {}).get("Authorization")})
        status, body = self.responses.pop(0)
        return SimpleNamespace(status_code=status, json=lambda: body, headers={})


def _infra(provider, compute, *, is_mock=False):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User
    from api.services.provider_onboarding import seal_provider_credential

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    if provider == "gcp":
        code, region = PROJECT, "us-central1"
        identity = {"project_id": PROJECT, "service_account_email": f"launchpad-deployer@{PROJECT}.iam.gserviceaccount.com"}
        env = {"vpc_id": f"projects/{PROJECT}/global/networks/lp-b02f4af344f8-vpc",
               "cluster_arn": f"projects/{PROJECT}/locations/us-central1",
               "ecr_repository_url": SETUP["gcp"]["registry"]}
    else:
        code, region = SUBSCRIPTION, "westeurope"
        identity = {"tenant_id": TENANT, "subscription_id": SUBSCRIPTION, "client_id": CLIENT, "resource_group": RG}
        env = {"vpc_id": "vnet", "cluster_arn": ENV_ID, "ecr_repository_url": SETUP["azure"]["registry"],
               "alb_dns": "happyhill-1a2b3c4d.westeurope.azurecontainerapps.io"}
    infra = Infrastructure.objects.create(
        id=uuid.UUID(INFRA_ID), user=user, name="golden", cloud_provider=provider, compute_type=compute,
        code=code, region=region, provider_identity=identity,
        organization_id=uuid.uuid4(), is_cloud_authenticated=True,
    )
    Infrastructure.objects.filter(id=infra.id).update(
        is_mock=is_mock, provider_credential=seal_provider_credential(SECRET) if provider == "azure" else None,
    )
    infra.refresh_from_db()
    environment = Environment.objects.create(infrastructure=infra, status="ACTIVE", **env)
    return infra, environment


@pytest.fixture(autouse=True)
def _keys(monkeypatch, settings):
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"gcp", "azure"})


def _params(provider, names):
    setup = SETUP[provider]
    return {n: (PARAMS[n].format(**setup) if isinstance(PARAMS[n], str) else
                {k: v.format(**setup) for k, v in PARAMS[n].items()} if isinstance(PARAMS[n], dict) else PARAMS[n])
            for n in names}


def _run(provider, compute, operation):
    adapter = ADAPTERS[provider]
    infra, environment = _infra(provider, compute)
    spec = ro.load_operations(provider)[operation]
    if spec.get("context") == "build":
        _enable_builds(infra, environment)
        with patch.object(type(adapter), "_verify_build_bucket", lambda *a: None, create=True):
            base = adapter.build_context(infra, environment)
    else:
        base = adapter.runtime_context(infra, environment)
    ctx = ro.operation_context(provider, base, ro.validate_params(spec["params"], _params(provider, spec["params"])))
    session = FakeSession(CANNED[(provider, operation)])
    result = ro.run_operation(operation, spec["steps"], ctx, token_for=lambda aud: f"token:{aud}",
                              session=session, sleep=lambda _s: None, clock=lambda: 0)
    return {"requests": session.requests, "result": result}


def _enable_builds(infra, environment):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure

    Infrastructure.objects.filter(id=infra.id).update(policy_version=ADAPTERS[infra.cloud_provider].current_policy_version())
    Environment.objects.filter(id=environment.id).update(build_project="build-project", build_source_bucket="source")
    infra.refresh_from_db()
    environment.refresh_from_db()


def _check(name, recording):
    path = GOLDEN_DIR / f"{name}.json"
    text = json.dumps(recording, indent=2, sort_keys=True) + "\n"
    if os.environ.get("LAUNCHPAD_UPDATE_GOLDEN") == "1":
        GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    assert path.exists(), f"missing golden {path}; generate with LAUNCHPAD_UPDATE_GOLDEN=1"
    assert text == path.read_text(), f"{name} drifted from {path.name}"


CASES = [(p, c, op) for p, c in (("gcp", "cloud_run"), ("azure", "container_apps")) for op in ro.operation_names(p)]


@pytest.mark.parametrize("provider,compute,operation", CASES, ids=[f"{p}-{op}" for p, _, op in CASES])
def test_operation_requests_and_results_are_pinned(provider, compute, operation):
    recording = _run(provider, compute, operation)
    flat = json.dumps(recording)
    assert SECRET not in flat and "client_secret" not in flat
    _check(f"{provider}_{operation}", recording)


RUNTIME_OPERATIONS = ["build_cancel", "build_logs", "build_start", "build_status", "build_upload",
                      "deploy", "domain", "logs", "metrics", "rollback", "sleep", "wake"]


def test_both_providers_offer_the_same_runtime_operations():
    assert ro.operation_names("gcp") == RUNTIME_OPERATIONS
    assert ro.operation_names("azure") == sorted([*RUNTIME_OPERATIONS, "registry_login"])


def test_registry_login_sends_the_arm_token_only_in_the_exchange_body_to_the_customers_registry():
    recording = _run("azure", "container_apps", "registry_login")
    [request] = recording["requests"]
    assert request["url"] == "https://lpb02f4af344f8.azurecr.io/oauth2/exchange"
    assert request["authorization"] is None
    assert request["form"] == {"grant_type": "access_token", "service": "lpb02f4af344f8.azurecr.io",
                               "tenant": TENANT, "access_token": "token:arm"}
    assert recording["result"] == {"registry": "lpb02f4af344f8.azurecr.io",
                                   "username": "00000000-0000-0000-0000-000000000000",
                                   "password": "fake", "expires_in": 10800}


def test_deploy_results_carry_provider_urls():
    assert _run("gcp", "cloud_run", "deploy")["result"]["url"] == "https://shop-api-x7k2p9q4ma-uc.a.run.app"
    assert _run_azure_url() == "https://shop-api.happyhill-1a2b3c4d.westeurope.azurecontainerapps.io"


def _run_azure_url():
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure

    Environment.objects.all().delete()
    Infrastructure.objects.all().delete()
    return _run("azure", "container_apps", "deploy")["result"]["url"]


@pytest.mark.parametrize("name,value", [
    ("service", "Shop_API"), ("service", "a" * 60), ("image", "docker.io/evil:latest; rm -rf"),
    ("port", 0), ("port", "8080"), ("cpu", "3"), ("memory_mib", 99999), ("revision", "../../x"),
    ("domain", "-bad-.example.com"), ("since", "yesterday"), ("env", {"BAD-NAME": "x"}),
    ("env", {"OK": "${file(\"/etc/passwd\")}"}), ("secret_env", {"OK": "has spaces"}),
])
def test_parameters_are_validated(name, value):
    with pytest.raises(ro.RuntimeOperationError):
        ro.validate_params([name], {name: value})


def test_values_unsafe_in_urls_are_refused():
    with pytest.raises(ro.RuntimeOperationError, match="not safe in a URL"):
        ro.render_request({"method": "GET", "url": "{x}/a", "audience": "arm"}, {"x": "a?b=c"})


def test_poll_failure_and_timeout_are_reported():
    steps = [{"method": "GET", "url": "https://h/x", "audience": "arm",
              "poll": {"path": "body.s", "done": ["ok"], "fail": ["bad"], "interval_seconds": 1, "timeout_seconds": 5}}]
    with pytest.raises(ro.RuntimeOperationError, match="ended in state bad"):
        ro.run_operation("deploy", steps, {}, token_for=lambda a: "t", session=FakeSession([(200, {"s": "bad"})]),
                         sleep=lambda _s: None, clock=lambda: 0)
    ticks = iter(range(100))
    with pytest.raises(ro.RuntimeOperationError, match="did not finish"):
        ro.run_operation("deploy", steps, {}, token_for=lambda a: "t",
                         session=FakeSession([(200, {"s": "wait"})] * 10),
                         sleep=lambda _s: None, clock=lambda: next(ticks) * 3)


def test_provider_errors_are_named_without_bodies():
    steps = [{"method": "GET", "url": "https://h/x", "audience": "arm"}]
    session = FakeSession([(403, {"error": {"code": "AuthorizationFailed", "message": f"secret {SECRET}"}})])
    with pytest.raises(ro.RuntimeOperationError) as e:
        ro.run_operation("deploy", steps, {}, token_for=lambda a: "t", session=session)
    assert str(e.value) == "deploy step 1 failed: AuthorizationFailed (HTTP 403)"


def _post(infra, operation="deploy", params=None):
    request = factory.post("/api/v1/internal/infrastructures/runtime-operation/",
                           {"infrastructure_id": str(infra.id), "operation": operation, "params": params or {}},
                           format="json")
    return infrastructure_runtime_operation(request)


def test_endpoint_runs_azure_deploy_with_the_principal_token():
    infra, _ = _infra("azure", "container_apps")
    session = FakeSession(CANNED[("azure", "deploy")])
    with patch.object(ro, "time") as fake_time, \
            patch("api.cloud_providers.azure.cluster_access.token_for_audience", lambda creds, aud: f"token:{aud}"), \
            patch("requests.Session", lambda: session):
        fake_time.sleep, fake_time.monotonic = (lambda _s: None), (lambda: 0)
        response = _post(infra, params=_params("azure", ro.load_operations("azure")["deploy"]["params"]))
    assert response.status_code == 200, response.data
    assert response.data == {
        "url": "https://shop-api.happyhill-1a2b3c4d.westeurope.azurecontainerapps.io",
        "revision": "shop-api--rev3", "service_ref": AZ_APP["id"],
    }
    assert response["Cache-Control"] == "no-store"
    assert all(r["authorization"] == "Bearer token:arm" for r in session.requests)


def test_endpoint_gcp_connected_before_keyless_access_is_refused():
    infra, _ = _infra("gcp", "cloud_run")
    response = _post(infra, params=_params("gcp", ro.load_operations("gcp")["deploy"]["params"]))
    assert response.status_code == 409
    assert "before keyless access" in response.data["error"]


def test_endpoint_refuses_unknown_operations_and_bad_params():
    infra, _ = _infra("azure", "container_apps")
    assert "no runtime operation" in _post(infra, operation="delete_everything").data["error"]
    assert _post(infra, params={"service": "x"}).data["error"] == "missing parameter image"


def test_endpoint_flag_off_refuses(settings):
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    infra, _ = _infra("azure", "container_apps")
    response = _post(infra)
    assert response.status_code == 409 and "not enabled" in response.data["error"]


@pytest.mark.parametrize("provider,compute,kwargs", [
    ("azure", "container_apps", {"is_mock": True}),
    ("azure", "aks", {}),
    ("gcp", "gke_autopilot", {}),
])
def test_endpoint_not_found_for_mock_and_non_container_infrastructures(provider, compute, kwargs):
    infra, _ = _infra(provider, compute, **kwargs)
    assert _post(infra).status_code == 404


def test_endpoint_needs_the_internal_token(settings):
    from shared.middleware.internal_auth import InternalAuthMiddleware

    path = "/api/v1/internal/infrastructures/runtime-operation/"
    assert path not in (Path(__file__).resolve().parents[2] / "core" / "settings.py").read_text()
    settings.INTERNAL_AUTH_TOKEN = "internal-secret"
    settings.INTERNAL_AUTH_EXEMPT_PATHS = ["/health"]
    settings.INTERNAL_AUTH_EXEMPT_PREFIXES = []
    middleware = InternalAuthMiddleware(lambda request: SimpleNamespace(status_code=200))
    assert middleware(factory.post(path)).status_code == 401
    assert middleware(factory.post(path, HTTP_X_INTERNAL_TOKEN="internal-secret")).status_code == 200


def test_messages_survive_log_redaction():
    from api.services.log_redaction import redact_provisioning_text

    for text in ("This infrastructure has no active environment yet",
                 "This infrastructure has no container registry yet",
                 "Azure has no serverless runtime for this infrastructure"):
        assert redact_provisioning_text(text).text == text


def test_registry_login_serves_every_compute_kind_but_runtime_operations_only_containers():
    assert ro.operation_kinds("azure", "registry_login") == ("containers", "kubernetes", "vm")
    assert ro.operation_kinds("azure", "deploy") == ("containers",)
    infra, _ = _infra("azure", "aks")
    assert _post(infra, operation="deploy").status_code == 404
    response = _post(infra, operation="registry_login")
    assert response.status_code != 404
