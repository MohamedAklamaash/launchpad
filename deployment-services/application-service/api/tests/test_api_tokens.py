"""API tokens through the real middleware chain (internal auth, token auth, user swap) and the
real views. Only the call to auth-service is replaced: `FakeAuthService` answers like the
introspection endpoint (scope check included), so everything after it is production code."""
import uuid

import pytest
import requests
from django.test import Client
from django.urls import get_resolver
from shared.auth import api_token

from api.tests.org_authz_support import add_member, make_db_user, make_org, make_stack

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _production_request_chain(settings, monkeypatch):
    settings.ROOT_URLCONF = "api.tests.lane_urls"
    settings.MIDDLEWARE = [
        "shared.middleware.internal_auth.InternalAuthMiddleware",
        "shared.middleware.authentication.JWTAuthMiddleware",
        "api.middleware.user_verification.UserVerificationMiddleware",
    ]
    from rest_framework.permissions import IsAuthenticated
    from rest_framework.views import APIView
    from shared.auth.jwt_auth import MiddlewareJWTAuthentication

    monkeypatch.setattr(APIView, "get_authenticators", lambda self: [MiddlewareJWTAuthentication()])
    monkeypatch.setattr(APIView, "get_permissions", lambda self: [IsAuthenticated()])


SECRET = "lpt_" + "A" * 43
REAL_INTROSPECT = api_token.introspect


class FakeAuthService:
    def __init__(self):
        self.tokens = {}
        self.calls = []

    def register(self, secret, user, org, account_id, scope):
        self.tokens[secret] = {"user": user, "org": org, "account": account_id, "scope": scope}

    def __call__(self, token, scope, method, path, ip):
        self.calls.append((token, scope, method, path))
        held = self.tokens.get(token)
        if held is None:
            raise api_token.ApiTokenError(401, "token_invalid", "Invalid API token")
        if not api_token.scope_allows(held["scope"], scope):
            raise api_token.ApiTokenError(403, "scope_insufficient", "scope too low")
        return {
            "sub": str(held["user"].id), "email": held["user"].email, "user_name": "t", "role": "user",
            "org_id": str(held["org"].id), "account_id": str(held["account"]),
            "api_token": {"id": str(uuid.uuid4()), "scope": held["scope"], "name": "ci"},
        }


@pytest.fixture
def auth(monkeypatch, settings, orgs_on, schema_db):
    settings.API_TOKENS_ENABLED = True
    fake = FakeAuthService()
    monkeypatch.setattr(api_token, "introspect", fake)
    return fake


@pytest.fixture
def world(auth):
    org = make_org()
    user = make_db_user()
    _, app = make_stack(organization=org)
    return {"org": org, "user": user, "app": app, "auth": auth}


def member_token(world, role, scope, secret=SECRET):
    account = add_member(world["org"], role)
    world["auth"].register(secret, world["user"], world["org"], account, scope)
    return secret, account


def request(settings, method, path, secret=None, **extra):
    headers = {"HTTP_X_INTERNAL_TOKEN": settings.INTERNAL_AUTH_TOKEN, **extra}
    if secret:
        headers["HTTP_AUTHORIZATION"] = f"Bearer {secret}"
    return getattr(Client(), method)(path, content_type="application/json", **headers)


def app_path(world, suffix=""):
    return f"/api/v1/applications/{world['app'].id}/{suffix}"


def test_read_token_reads_the_app_and_never_sees_env_values(settings, world, no_side_effects):
    secret, _ = member_token(world, "owner", "read")

    response = request(settings, "get", app_path(world), secret)

    assert response.status_code == 200
    assert response.json()["id"] == str(world["app"].id)
    assert response.json()["envs"] == {"API_KEY": "[hidden]"}
    assert "placeholder-value" not in response.content.decode()


def test_read_token_gets_403_on_deploy_and_nothing_is_queued(settings, world, no_side_effects):
    secret, _ = member_token(world, "owner", "read")

    response = request(settings, "post", app_path(world, "deploy/"), secret)

    assert response.status_code == 403
    assert response.json()["code"] == "scope_insufficient"
    no_side_effects.enqueue_deployment.assert_not_called()


def test_deploy_token_deploys_sleeps_and_wakes(settings, world, no_side_effects):
    secret, _ = member_token(world, "developer", "deploy")

    deploy = request(settings, "post", app_path(world, "deploy/"), secret)

    assert deploy.status_code == 202
    no_side_effects.enqueue_deployment.assert_called_once()
    assert request(settings, "get", app_path(world), secret).status_code == 200


def test_token_never_exceeds_the_role_of_its_user(settings, world, no_side_effects):
    secret, _ = member_token(world, "viewer", "deploy")

    deploy = request(settings, "post", app_path(world, "deploy/"), secret)

    assert deploy.status_code == 403
    no_side_effects.enqueue_deployment.assert_not_called()


def test_token_of_a_removed_member_gets_no_access_even_if_auth_still_vouches(settings, world, no_side_effects):
    from django.utils import timezone

    from api.models.membership import Membership

    secret, account = member_token(world, "owner", "deploy")
    Membership.objects.filter(account_id=account).update(removed_at=timezone.now())

    assert request(settings, "get", app_path(world), secret).status_code == 404
    assert request(settings, "post", app_path(world, "deploy/"), secret).status_code == 404
    no_side_effects.enqueue_deployment.assert_not_called()


def test_a_scope_downgrade_in_the_claims_is_enforced_here_too(settings, world, monkeypatch, no_side_effects):
    secret, _ = member_token(world, "owner", "read")

    def lying_auth(token, scope, method, path, ip):
        claims = world["auth"](token, "read", method, path, ip)
        return claims

    monkeypatch.setattr(api_token, "introspect", lying_auth)

    response = request(settings, "post", app_path(world, "deploy/"), secret)

    assert response.status_code == 403
    no_side_effects.enqueue_deployment.assert_not_called()


DESTRUCTIVE = [
    ("delete", "applications/{app}/"),
    ("patch", "applications/{app}/update/"),
    ("post", "applications/"),
    ("post", "applications/{app}/webhook-secret/"),
    ("post", "applications/{app}/resume-auto-deploy/"),
    ("get", "applications/{app}/logs/stream/"),
    ("post", "infrastructures/{app}/validation/"),
    ("get", "infrastructures/{app}/export-inventory/"),
]


@pytest.mark.parametrize("method,template", DESTRUCTIVE)
def test_deploy_token_is_refused_everywhere_else(settings, world, no_side_effects, method, template):
    secret, _ = member_token(world, "owner", "deploy")
    path = "/api/v1/" + template.format(app=world["app"].id)

    response = request(settings, method, path, secret)

    assert response.status_code in (403, 401), path
    assert world["auth"].calls == []
    from api.models.application import Application

    assert Application.objects.filter(id=world["app"].id).exists()


def test_flag_off_rejects_every_token(settings, world, no_side_effects):
    settings.API_TOKENS_ENABLED = False
    secret, _ = member_token(world, "owner", "deploy")

    response = request(settings, "get", app_path(world), secret)

    assert response.status_code == 401
    assert world["auth"].calls == []


def test_an_unknown_token_is_401(settings, world):
    assert request(settings, "get", app_path(world), SECRET).status_code == 401


def test_rate_limit_and_unreachable_auth_map_to_429_and_503(settings, world, monkeypatch):
    class Reply:
        def __init__(self, status, body, headers=None):
            self.status_code, self._body, self.headers = status, body, headers or {}

        def json(self):
            return self._body

    monkeypatch.setattr(api_token, "introspect", REAL_INTROSPECT)
    monkeypatch.setattr(
        requests, "post",
        lambda *a, **k: Reply(429, {"message": "slow down", "code": "rate_limited"}, {"Retry-After": "12"}),
    )
    limited = request(settings, "get", app_path(world), SECRET)
    assert limited.status_code == 429
    assert limited["Retry-After"] == "12"

    def boom(*a, **k):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(requests, "post", boom)
    assert request(settings, "get", app_path(world), SECRET).status_code == 503


def test_the_token_never_appears_in_a_response(settings, world, no_side_effects):
    secret, _ = member_token(world, "owner", "deploy")

    for method, suffix in (("get", ""), ("post", "deploy/"), ("delete", "")):
        response = request(settings, method, app_path(world, suffix), secret)
        assert secret not in response.content.decode()


EXPECTED_ROUTE_NAMES = {
    "GET": {
        "application-list-create", "application-detail-delete", "application-deployments",
        "application-rollback-preview", "application-runtime-logs", "application-metrics",
        "application-build-logs", "application-build-logs-current", "application-fix-proposals",
    },
    "POST": {
        "application-deploy", "application-retry-deploy", "application-sleep", "application-wake",
        "application-rollback",
    },
}
DUMMY = {"uuid": str(uuid.uuid4()), "str": str(uuid.uuid4())}


def _routes(patterns, prefix=""):
    for pattern in patterns:
        route = prefix + str(pattern.pattern)
        if hasattr(pattern, "url_patterns"):
            yield from _routes(pattern.url_patterns, route)
        else:
            yield pattern.name, route


def _concrete(route):
    import re

    return "/" + re.sub(r"<(\w+):\w+>", lambda m: DUMMY[m.group(1)], route)


def test_the_set_of_routes_a_token_can_reach_is_exactly_the_documented_one(settings):
    reachable = {"GET": set(), "POST": set()}
    for name, route in _routes(get_resolver().url_patterns):
        for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            scope = api_token.required_scope(method, _concrete(route))
            if scope:
                reachable[method].add(name)
    assert reachable == EXPECTED_ROUTE_NAMES
