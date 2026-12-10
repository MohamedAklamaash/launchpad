"""Cross-provider tenant isolation, secret handling and the production guard, end to end through
the real URL router and middleware chain (InternalAuth + JWT with signed org tokens), for every
provider in the catalog. No cloud account, broker or Redis: the queue, producer and role cache
are stubbed, everything else is the service's own code.

The same scenario runs live against a demo stack in scratch tooling (lp-mc-sec review); this is
the CI-sized copy.
"""
import base64
import dataclasses
import json
import os
import sys
import time
import types
import uuid
from unittest.mock import MagicMock

import jwt
import pytest
from api.tests.org_authz_support import add_member, make_db_user, make_org
from django.test import Client
from django.urls import include
from django.urls import path as route
from shared.cloud_catalog import PROVIDER_IDS

pytestmark = pytest.mark.django_db

INTERNAL = "x" * 40
AZURE_SECRET = "xp-azure-client-secret-must-never-be-echoed"
CHAIN = ["shared.middleware.internal_auth.InternalAuthMiddleware", "shared.middleware.authentication.JWTAuthMiddleware"]
CALLBACK = "/api/v1/infrastructures/onboarding/callback/"

PLAN = {
    "aws": {"compute": "ecs_fargate", "region": "us-east-1", "code": "512345678901", "engine": "postgres"},
    "gcp": {"compute": "cloud_run", "region": "europe-west1", "code": "xp-tenant-a-1", "engine": "postgres"},
    "azure": {"compute": "container_apps", "region": "eastus", "code": "0b7f3c1e-5d2a-4c3b-9e8f-0a1b2c3d4e5f",
              "engine": "mysql"},
    "byo": {"compute": "byo_k8s", "region": None, "code": "xp-cluster-a", "engine": None},
}


# The service's routes as core.urls mounts them, without the admin site test_settings omits.
urlpatterns = [route("api/v1/", include("api.routes"))]


def _identity(provider):
    code = PLAN[provider]["code"]
    if provider == "gcp":
        return {"project_id": code, "service_account_email": f"launchpad-deployer@{code}.iam.gserviceaccount.com"}
    if provider == "azure":
        return {"tenant_id": str(uuid.uuid4()), "subscription_id": code, "client_id": str(uuid.uuid4()),
                "resource_group": "launchpad-xp"}
    if provider == "byo":
        return {"server": f"https://{code}.k8s.mock.invalid", "namespace": "launchpad",
                "service_account": "launchpad-deployer", "cluster_uid": str(uuid.uuid4()), "ingress_class": "nginx"}
    return {"account_id": code}


def test_every_catalog_provider_is_covered():
    assert set(PLAN) == set(PROVIDER_IDS)


def _production_drf_defaults(monkeypatch):
    """core/settings.py authenticates every DRF view from the JWT middleware and requires a user;
    test_settings empties both, and @api_view froze that into each view at import. Restore the
    production defaults for views that declare none."""
    from rest_framework.permissions import IsAuthenticated
    from rest_framework.views import APIView
    from shared.auth.jwt_auth import MiddlewareJWTAuthentication

    authenticators, permissions = APIView.get_authenticators, APIView.get_permissions
    monkeypatch.setattr(APIView, "get_authenticators", lambda self: authenticators(self) or [
        MiddlewareJWTAuthentication()])
    monkeypatch.setattr(APIView, "get_permissions", lambda self: permissions(self) or [IsAuthenticated()])


@pytest.fixture
def mode(monkeypatch, settings):
    """mode("dev") / mode("prod"): what MODE and DEMO_MODE would be on a demo / production stack."""
    from api.common.envs import application

    original = application.app_config

    def apply(value):
        replaced = dataclasses.replace(original, mode=value)
        for name, module in list(sys.modules.items()):
            held = getattr(module, "app_config", None) if (name == "api" or name.startswith("api.")) else None
            if held is not None and (held is original or getattr(held, "mode", None) in ("dev", "prod")):
                monkeypatch.setattr(module, "app_config", replaced)
        settings.DEMO_MODE = value == "dev"

    return apply


@pytest.fixture
def stack(settings, orgs_on, monkeypatch, mode):
    settings.JWT_SECRET = uuid.uuid4().hex * 2
    settings.MIDDLEWARE = CHAIN
    settings.ROOT_URLCONF = __name__
    _production_drf_defaults(monkeypatch)
    settings.INTERNAL_AUTH_TOKEN = INTERNAL
    settings.INTERNAL_AUTH_EXEMPT_PATHS = [CALLBACK]
    monkeypatch.setenv("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", base64.b64encode(os.urandom(32)).decode())
    queue = types.ModuleType("api.services.infra_queue")
    queue.InfraQueue = MagicMock()
    monkeypatch.setitem(sys.modules, "api.services.infra_queue", queue)
    monkeypatch.setattr("api.services.infrastructure.InfraQueue", queue.InfraQueue, raising=False)
    monkeypatch.setattr("api.messaging.producer.producer.infra_producer", MagicMock())
    monkeypatch.setattr("shared.ratelimit.budget.customer_call_budget", lambda *a, **k: None)
    mode("dev")
    return settings


class Tenant:
    def __init__(self, settings, label):
        self.label = label
        self.org = make_org()
        self.account = add_member(self.org, "owner")
        self.user = make_db_user(role="user")
        claims = {"sub": str(self.user.id), "org_id": str(self.org.id), "account_id": str(self.account),
                  "exp": int(time.time()) + 600}
        self.token = jwt.encode(claims, settings.JWT_SECRET, algorithm="HS256")
        self.client = Client()
        self.bodies = []

    def call(self, method, path, body=None, auth=True):
        headers = {"HTTP_X_INTERNAL_TOKEN": INTERNAL}
        if auth:
            headers["HTTP_AUTHORIZATION"] = f"Bearer {self.token}"
        kwargs = {"data": json.dumps(body), "content_type": "application/json"} if body is not None else {}
        response = getattr(self.client, method.lower())(f"/api/v1{path}", **kwargs, **headers)
        text = response.content.decode(errors="replace")
        self.bodies.append((method, path, text))
        try:
            return response.status_code, json.loads(text) if text.strip() else None
        except ValueError:
            return response.status_code, text


def _create(tenant, provider, name=None):
    plan = PLAN[provider]
    status, body = tenant.call("POST", "/infrastructures/", {
        "name": name or f"xp-{provider}", "cloud_provider": provider, "compute_type": plan["compute"],
        "region": plan["region"], "max_cpu": 8, "max_memory": 16, "code": plan["code"]})
    return status, body


def _callback(tenant, infra, provider, *, token=None, claimed=None, identity=None, mock=True):
    body = {"infra_id": infra["id"], "onboarding_token": token or infra["onboarding_token"],
            "provider": claimed or provider, "account_id": PLAN[provider]["code"],
            "identity": identity or _identity(provider), "mock": mock}
    if provider == "azure":
        body["credentials"] = {"client_secret": AZURE_SECRET}
    return tenant.call("POST", CALLBACK.removeprefix("/api/v1"), body, auth=False)


@pytest.fixture
def tenants(stack):
    return Tenant(stack, "A"), Tenant(stack, "B")


def _active(infra_id):
    from api.models.environment import Environment

    Environment.objects.filter(infrastructure_id=infra_id).update(status="ACTIVE")


@pytest.mark.parametrize("provider", list(PLAN))
def test_onboarding_binding_replay_and_secrets(tenants, provider):
    a, _ = tenants
    status, infra = _create(a, provider)
    assert status == 201, infra
    token = infra["onboarding_token"]
    assert token and infra["is_mock"] is True

    assert _callback(a, infra, provider, token="wrong-" + token)[0] == 403
    other = "gcp" if provider != "gcp" else "azure"
    assert _callback(a, infra, provider, claimed=other)[0] in (400, 403, 404)
    if provider == "gcp":
        forged = {**_identity("gcp"), "service_account_email": "x@another-project-9.iam.gserviceaccount.com"}
        assert _callback(a, infra, provider, identity=forged)[0] == 400
    if provider == "azure":
        forged = {**_identity("azure"), "subscription_id": str(uuid.uuid4())}
        assert _callback(a, infra, provider, identity=forged)[0] in (403, 404)

    status, body = _callback(a, infra, provider)
    assert status in (200, 202), body
    assert _callback(a, infra, provider)[0] == 403

    status, detail = a.call("GET", f"/infrastructures/{infra['id']}/")
    assert status == 200 and detail["is_cloud_authenticated"] is True
    assert "onboarding_token" not in detail and "provider_credential" not in detail
    for method, path, text in a.bodies:
        if path != "/infrastructures/" or method != "POST":
            assert token not in text, f"onboarding token echoed by {method} {path}"
        assert AZURE_SECRET not in text, f"client secret echoed by {method} {path}"
        assert "enc:v1:" not in text, f"sealed credential returned by {method} {path}"


@pytest.mark.parametrize("provider", list(PLAN))
def test_another_tenant_sees_and_changes_nothing(tenants, provider):
    from api.models.infrastructure import Infrastructure

    a, b = tenants
    status, infra = _create(a, provider)
    assert status == 201
    assert _callback(a, infra, provider)[0] in (200, 202)
    _active(infra["id"])
    iid = infra["id"]

    probes = [
        ("GET", f"/infrastructures/{iid}/", None),
        ("PATCH", f"/infrastructures/{iid}/update/", {"name": "pwned"}),
        ("POST", f"/infrastructures/{iid}/reissue-token/", {}),
        ("POST", f"/infrastructures/{iid}/reprovision/", {}),
        ("GET", f"/infrastructures/{iid}/logs/", None),
        ("GET", f"/infrastructures/{iid}/costs/", None),
        ("GET", f"/infrastructures/{iid}/databases/", None),
        ("POST", f"/infrastructures/{iid}/databases/", {"name": "steal", "engine": PLAN[provider]["engine"]}),
        ("GET", f"/infrastructures/{iid}/evidence-pack/", None),
        ("GET", f"/infrastructures/{iid}/exit-export/", None),
        ("DELETE", f"/infrastructures/{iid}/", None),
    ]
    for method, path, body in probes:
        status, response = b.call(method, path, body)
        assert status in (403, 404), f"tenant B {method} {path} -> {status} {response}"

    status, listed = b.call("GET", "/infrastructures/")
    assert status == 200 and iid not in json.dumps(listed)
    row = Infrastructure.objects.get(id=iid)
    assert row.name == f"xp-{provider}" and row.exited_at is None


def test_a_provider_without_databases_refuses_every_engine(tenants):
    a, _ = tenants
    status, infra = _create(a, "byo")
    assert _callback(a, infra, "byo")[0] in (200, 202)
    _active(infra["id"])
    for engine in ("postgres", "mysql", "redis", "docdb"):
        status, _ = a.call("POST", f"/infrastructures/{infra['id']}/databases/", {
            "name": "nodb", "engine": engine, "engine_version": "16", "instance_class": "db.t3.micro",
            "allocated_storage": 20})
        assert status == 400, f"byo accepted engine {engine}"


@pytest.mark.parametrize("provider", [p for p in PLAN if PLAN[p]["engine"]])
def test_database_engines_follow_the_provider_catalog(tenants, provider):
    a, _ = tenants
    status, infra = _create(a, provider)
    assert _callback(a, infra, provider)[0] in (200, 202)
    _active(infra["id"])
    status, caps = a.call("GET", "/capabilities/")
    offer = next(p for p in caps["providers"] if p["id"] == provider)
    engines = {d["engine"]: d for d in offer["databases"]}
    spec = engines[PLAN[provider]["engine"]]
    body = {"name": "xpdb", "engine": spec["engine"], "engine_version": spec["versions"][0],
            "instance_class": spec["instance_classes"][0], "allocated_storage": 20}
    status, created = a.call("POST", f"/infrastructures/{infra['id']}/databases/", body)
    assert status in (200, 201, 202), created
    for engine in ("mongodb", "docdb", "cassandra"):
        if engine not in engines:
            status, _ = a.call("POST", f"/infrastructures/{infra['id']}/databases/", {**body, "name": "bad",
                                                                                       "engine": engine})
            assert status == 400, f"{provider} accepted engine {engine}"
    status, _ = a.call("POST", f"/infrastructures/{infra['id']}/databases/",
                       {**body, "name": "bad2", "instance_class": "db.x99.huge"})
    assert status == 400


@pytest.mark.parametrize("provider,body", [
    ("aws", {"compute_type": "aks"}),
    ("gcp", {"compute_type": "eks"}),
    ("azure", {"compute_type": "cloud_run"}),
    ("gcp", {"region": "us-east-1"}),
    ("azure", {"region": "europe-west1"}),
    ("azure", {"code": "512345678901"}),
    ("gcp", {"code": "Not_A_Project"}),
])
def test_cross_provider_combinations_are_refused(tenants, provider, body):
    a, _ = tenants
    plan = PLAN[provider]
    status, response = a.call("POST", "/infrastructures/", {
        "name": "xp-bad", "cloud_provider": provider, "compute_type": plan["compute"], "region": plan["region"],
        "max_cpu": 8, "max_memory": 16, "code": plan["code"], **body})
    assert status == 400, response


@pytest.mark.parametrize("provider", list(PLAN))
def test_production_mode_refuses_demo_rows_and_mock_runs(tenants, mode, provider):
    a, _ = tenants
    status, infra = _create(a, provider)
    assert status == 201
    mode("prod")

    status, body = _callback(a, infra, provider, mock=True)
    assert status in (400, 409) and body["code"] in (
        "mock_script_rejected", "demo_infrastructure", "provider_preview_unavailable"), body
    status, body = _callback(a, infra, provider, mock=False)
    assert status in (400, 403, 409, 503), body
    status, body = a.call("POST", f"/infrastructures/{infra['id']}/reprovision/", {})
    assert status in (409, 503), body

    from api.models.infrastructure import Infrastructure

    assert Infrastructure.objects.get(id=infra["id"]).onboarding_token_used_at is None


@pytest.mark.parametrize("provider", ["gcp", "azure"])
def test_production_mode_refuses_preview_providers(tenants, mode, provider):
    a, _ = tenants
    mode("prod")
    status, body = _create(a, provider)
    assert status == 400 and "Preview" in json.dumps(body), body
    status, caps = a.call("GET", "/capabilities/")
    offer = next(p for p in caps["providers"] if p["id"] == provider)
    assert offer.get("available") is False


def test_cluster_access_is_internal_only(tenants):
    a, _ = tenants
    _, infra = _create(a, "azure")
    path = f"/api/v1/internal/infrastructures/cluster-access/?infrastructure_id={infra['id']}"
    response = Client().get(path, HTTP_AUTHORIZATION=f"Bearer {a.token}")
    assert response.status_code in (401, 403)
    response = Client().get(path, HTTP_X_INTERNAL_TOKEN=INTERNAL)
    assert response.status_code == 404  # a demo row never reaches the broker
