"""API tokens through the real middleware chain of infrastructure-service. Only the call to
auth-service is replaced; routing, role resolution and the views are production code."""
import re
import uuid

import pytest
from api.tests.org_authz_support import add_member, make_db_user, make_infra, make_org
from django.test import Client
from django.urls import get_resolver
from shared.auth import api_token

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _production_request_chain(settings, monkeypatch):
    settings.ROOT_URLCONF = "api.tests.lane_urls"
    settings.MIDDLEWARE = [
        "shared.middleware.internal_auth.InternalAuthMiddleware",
        "shared.middleware.authentication.JWTAuthMiddleware",
    ]
    from rest_framework.permissions import IsAuthenticated
    from rest_framework.views import APIView
    from shared.auth.jwt_auth import MiddlewareJWTAuthentication

    monkeypatch.setattr(APIView, "get_authenticators", lambda self: [MiddlewareJWTAuthentication()])
    monkeypatch.setattr(APIView, "get_permissions", lambda self: [IsAuthenticated()])


SECRET = "lpt_" + "B" * 43


@pytest.fixture
def world(monkeypatch, settings, orgs_on):
    settings.API_TOKENS_ENABLED = True
    org = make_org()
    user = make_db_user()
    infra = make_infra(owner=user, organization=org)
    calls = []

    def fake_auth(token, scope, method, path, ip):
        calls.append((method, path))
        if token != SECRET:
            raise api_token.ApiTokenError(401, "token_invalid", "Invalid API token")
        held = world_state["scope"]
        if not api_token.scope_allows(held, scope):
            raise api_token.ApiTokenError(403, "scope_insufficient", "scope too low")
        return {
            "sub": str(user.id), "email": "e@example.com", "user_name": "t", "role": "user",
            "org_id": str(org.id), "account_id": str(world_state["account"]),
            "api_token": {"id": str(uuid.uuid4()), "scope": held, "name": "ci"},
        }

    world_state = {"scope": "read", "account": add_member(org, "owner")}
    monkeypatch.setattr(api_token, "introspect", fake_auth)
    return {"org": org, "user": user, "infra": infra, "calls": calls, "state": world_state}


def send(settings, method, path, secret=SECRET):
    return getattr(Client(), method)(
        path, content_type="application/json",
        HTTP_X_INTERNAL_TOKEN=settings.INTERNAL_AUTH_TOKEN, HTTP_AUTHORIZATION=f"Bearer {secret}",
    )


def test_read_token_lists_and_gets_infrastructure(settings, world):
    listing = send(settings, "get", "/api/v1/infrastructures/")
    detail = send(settings, "get", f"/api/v1/infrastructures/{world['infra'].id}/")

    assert listing.status_code == 200, listing.content
    assert detail.status_code == 200, detail.content
    assert SECRET not in listing.content.decode() + detail.content.decode()


FORBIDDEN = [
    ("delete", "infrastructures/{id}/"),
    ("post", "infrastructures/"),
    ("patch", "infrastructures/{id}/update/"),
    ("post", "infrastructures/{id}/nuke/"),
    ("post", "infrastructures/{id}/reprovision/"),
    ("post", "infrastructures/{id}/reissue-token/"),
    ("post", "infrastructures/{id}/exit/"),
    ("post", "infrastructures/script-api-key/"),
    ("post", "infrastructures/{id}/databases/"),
    ("post", "infrastructures/{id}/custom-domains/"),
    ("post", "infrastructures/{id}/inventory/actions/"),
    ("delete", "infrastructures/{id}/users/{id}/"),
    ("get", "infrastructures/{id}/costs/"),
    ("get", "infrastructures/{id}/evidence-pack/"),
    ("get", "infrastructures/{id}/exit-export/"),
    ("get", "organizations/ttl-default/"),
]


@pytest.mark.parametrize("scope", ["read", "deploy"])
@pytest.mark.parametrize("method,template", FORBIDDEN)
def test_no_token_scope_reaches_delete_nuke_members_cloud_or_token_routes(settings, world, scope, method, template):
    world["state"]["scope"] = scope
    path = "/api/v1/" + template.format(id=world["infra"].id)

    response = send(settings, method, path)

    assert response.status_code == 403, path
    assert world["calls"] == []
    from api.models import Infrastructure

    assert Infrastructure.objects.filter(id=world["infra"].id).exists()


def test_flag_off_rejects_tokens(settings, world):
    settings.API_TOKENS_ENABLED = False

    assert send(settings, "get", "/api/v1/infrastructures/").status_code == 401


def test_bad_token_is_401(settings, world):
    assert send(settings, "get", "/api/v1/infrastructures/", secret="lpt_" + "C" * 43).status_code == 401


def _routes(patterns, prefix=""):
    for pattern in patterns:
        route = prefix + str(pattern.pattern)
        if hasattr(pattern, "url_patterns"):
            yield from _routes(pattern.url_patterns, route)
        else:
            yield pattern.name, route


def test_the_routes_a_token_can_reach_in_this_service_are_exactly_two_reads(settings):
    reachable = set()
    for name, route in _routes(get_resolver().url_patterns):
        path = "/" + re.sub(r"<\w+:\w+>", str(uuid.uuid4()), route)
        for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            if api_token.required_scope(method, path) and "infrastructure" in path:
                reachable.add((method, name))
    assert reachable == {("GET", "infrastructure-list-create"), ("GET", "infrastructure-detail")}
