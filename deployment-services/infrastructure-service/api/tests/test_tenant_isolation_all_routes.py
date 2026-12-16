"""Tenant isolation on every route, driven through the real URL table.

Each route in api.routes that names an object is called, with every HTTP method its view
accepts, by an owner of a different organization. The answer must be the same 404 a
caller gets for an id that does not exist, and the owning organization's owner must not
get a 404 for the same call (so the case is not vacuous). A route added without an entry
here (or in NOT_TENANT_SCOPED) fails the completeness test."""
import uuid
from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from api.tests.org_authz_support import (
    add_member,
    call,
    make_db_user,
    make_infra,
    make_org,
    token_user,
)
from django.urls import URLPattern
from django.utils import timezone

pytestmark = pytest.mark.django_db

METHODS = ("get", "post", "put", "patch", "delete")
# Isolation for these is pinned in test_org_authz_matrix (only the caller's visible rows).
LIST_ROUTES = {"infrastructure-list-create", "infrastructure-running-costs", "inventory-summary"}

NOT_TENANT_SCOPED = {
    "organization-ttl-default": "scoped to the caller's own organization from the token; authz in test_org_ttl_default_matrix",
    "infrastructure-nuke-customer-report": "token-authenticated callback from the customer-run removal script",
    "script-api-key-issue": "scoped to the caller; issues the caller's own key",
    "infrastructure-policy-refresh-callback": "authenticated by the script API key (test_policy_refresh_callback.py)",
    "infrastructure-onboarding-callback": "authenticated by the onboarding token (test_onboarding_callback.py)",
    "infrastructure-consent-callback": "authenticated by the single-use consent state (test_azure_consent.py)",
    "custom-domain-disable-for-application": "internal S2S, X-INTERNAL-TOKEN only",
    "infrastructure-exit-status": "internal S2S, X-INTERNAL-TOKEN only",
    "infrastructure-cluster-access": "internal S2S, X-INTERNAL-TOKEN only (application-service K8s targets)",
    "infrastructure-agent-relay": "internal S2S, X-INTERNAL-TOKEN only (application-service over the BYO agent; test_byo_agent.py)",
    "k8s-agent-poll": "authenticated by the per-cluster agent token, bound to its infrastructure (test_byo_agent.py)",
    "k8s-agent-result": "authenticated by the per-cluster agent token, bound to its infrastructure (test_byo_agent.py)",
    "infrastructure-runtime-operation": "internal S2S, X-INTERNAL-TOKEN only (application-service serverless runtimes)",
    "infrastructure-session-credentials": "internal S2S, X-INTERNAL-TOKEN only (application-service keyless AWS sessions)",
    "health": "health probe",
    "ops-metrics": "aggregate operational gauges behind METRICS_TOKEN; no per-tenant data",
    "admin-kill-switch": "platform-wide pause behind PLATFORM_ADMIN_TOKEN; not routed by the gateway; no per-tenant data",
    "liveness": "health probe",
    "readiness": "health probe",
    "aws-regions": "static region list, no tenant data",
    "capabilities": "static capability list, no tenant data",
    "oidc-openid-configuration": "public OIDC discovery metadata, no tenant data",
    "oidc-jwks": "public signing keys only, no tenant data",
}


def _patterns():
    import api.routes

    return [p for p in api.routes.urlpatterns if isinstance(p, URLPattern)]


def _methods(pattern):
    view_class = getattr(pattern.callback, "cls", None) or getattr(pattern.callback, "view_class", None)
    return [m for m in METHODS if hasattr(view_class, m)]


def _id_kwargs(pattern):
    return sorted(pattern.pattern.converters)


ID_ROUTES = [p for p in _patterns() if _id_kwargs(p) and p.name not in NOT_TENANT_SCOPED]
CASES = [(p.name, m) for p in ID_ROUTES for m in _methods(p)]


@pytest.fixture(autouse=True)
def _no_side_effects(monkeypatch):
    fake = MagicMock()
    for target in ("api.services.nuke_service.InfraQueue", "api.services.infrastructure.InfraQueue",
                   "api.services.database_service.InfraQueue", "api.services.infra_queue.InfraQueue"):
        monkeypatch.setattr(target, fake)
    monkeypatch.setattr("api.messaging.producer.producer.infra_producer", MagicMock())


@pytest.fixture
def org(orgs_on, settings):
    settings.CFN_ONBOARDING_ENABLED = True
    return make_org()


BODIES = {
    "infrastructure-nuke": lambda: {"confirm_name": "x"},
    "custom-domain-list-create": lambda: {"hostname": f"{uuid.uuid4().hex[:8]}.example.com",
                                          "application_id": str(uuid.uuid4())},
}


def _stack(organization):
    from api.models.custom_domain import CustomDomain
    from api.models.database import Database
    from api.models.environment import Environment
    from api.models.nuke_run import NukeRun

    infra = make_infra(organization=organization)
    env = Environment.objects.get(infrastructure=infra)
    database = Database.objects.create(
        name=f"db{uuid.uuid4().hex[:6]}", environment=env, engine="postgres", engine_version="16",
        instance_class="db.t4g.micro", allocated_storage=20, status="ACTIVE", organization_id=organization.id,
    )
    domain = CustomDomain.objects.create(
        hostname=f"{uuid.uuid4().hex[:8]}.example.com", infrastructure=infra, application_id=uuid.uuid4(),
        status="PENDING", expires_at=timezone.now() + timedelta(days=1),
    )
    invited = make_db_user()
    infra.invited_users.add(invited)
    NukeRun.objects.create(infrastructure_id=infra.id, infrastructure_name=infra.name, user_id=infra.user_id,
                           confirm_name=infra.name)
    return {"infra_id": infra.id, "database_id": database.id, "domain_id": domain.id, "user_id": invited.id}


def _hit(factory, pattern, method, user, ids):
    kwargs = {name: str(ids[name]) for name in _id_kwargs(pattern)}
    data = BODIES.get(pattern.name, dict)() if method in ("post", "put", "patch") else None
    return call(factory, pattern.callback, user, method=method, data=data, **kwargs)


def _owner(org):
    return token_user(org=org, account_id=add_member(org, "owner"), fresh_auth=True)


def test_every_route_is_tenant_tested_or_exempt():
    names = {p.name for p in _patterns()}
    covered = {p.name for p in ID_ROUTES} | LIST_ROUTES
    unclassified = sorted(names - covered - set(NOT_TENANT_SCOPED))
    assert not unclassified, f"routes with no tenant-isolation coverage: {unclassified}"
    stale = sorted(set(NOT_TENANT_SCOPED) - names)
    assert not stale, f"stale NOT_TENANT_SCOPED entries: {stale}"


@pytest.mark.parametrize("name,method", CASES, ids=[f"{n}-{m}" for n, m in CASES])
def test_foreign_object_is_indistinguishable_from_a_missing_one(factory, org, name, method):
    pattern = next(p for p in ID_ROUTES if p.name == name)
    foreign_ids = _stack(make_org())
    missing_ids = {key: uuid.uuid4() for key in foreign_ids}
    outsider = _owner(org)

    foreign = _hit(factory, pattern, method, outsider, foreign_ids)
    missing = _hit(factory, pattern, method, outsider, missing_ids)

    assert foreign.status_code == 404, f"{method.upper()} {pattern.pattern}: foreign object -> {foreign.status_code}"
    assert missing.status_code == 404, f"{method.upper()} {pattern.pattern}: missing object -> {missing.status_code}"
    assert foreign.data == missing.data


NESTED_CASES = [(p.name, m) for p in ID_ROUTES if len(_id_kwargs(p)) > 1 for m in _methods(p)]


@pytest.mark.parametrize("name,method", NESTED_CASES, ids=[f"{n}-{m}" for n, m in NESTED_CASES])
def test_foreign_child_under_an_own_infrastructure_is_404(factory, org, name, method):
    pattern = next(p for p in ID_ROUTES if p.name == name)
    own, foreign = _stack(org), _stack(make_org())
    mixed = {**foreign, "infra_id": own["infra_id"]}
    assert _hit(factory, pattern, method, _owner(org), mixed).status_code == 404


@pytest.mark.parametrize("name,method", CASES, ids=[f"{n}-{m}" for n, m in CASES])
def test_the_owning_orgs_owner_reaches_the_same_object(factory, org, name, method):
    pattern = next(p for p in ID_ROUTES if p.name == name)
    resp = _hit(factory, pattern, method, _owner(org), _stack(org))
    assert resp.status_code != 404, (
        f"{method.upper()} {pattern.pattern}: the owner also gets 404 ({getattr(resp, 'data', None)}), "
        "so the isolation case proves nothing")


def test_list_never_includes_a_foreign_infrastructure(factory, org):
    from api.views.infrastructure import infrastructure_list_create

    own = _stack(org)
    _stack(make_org())
    listed = call(factory, infrastructure_list_create, _owner(org))
    assert listed.status_code == 200
    rows = listed.data if isinstance(listed.data, list) else listed.data.get("results", listed.data)
    assert {str(row["id"]) for row in rows} == {str(own["infra_id"])}


def test_inventory_summary_counts_only_the_callers_organization(factory, org, settings):
    """The Overview summary aggregates cached discovery snapshots; a foreign organization's
    snapshot never reaches it, and no snapshot is read from a cloud account to build it."""
    from api.models.discovery_snapshot import DiscoverySnapshot
    from api.views.discovery import inventory_summary

    settings.DEMO_MODE = True
    own = _stack(org)
    foreign = _stack(make_org())
    for ids in (own, foreign):
        DiscoverySnapshot.objects.create(
            infrastructure_id=ids["infra_id"], regions_key="us-east-1", fetched_at=timezone.now(),
            payload={"provider": "aws", "account_id": "1", "regions_scanned": ["us-east-1"], "fetched_at": "x",
                     "simulated": True, "partial": False, "sections": [{
                         "category": "kubernetes", "label": "k", "truncated": False, "access": [],
                         "items": [{"id": str(ids["infra_id"]), "kind": "eks:cluster", "category": "kubernetes",
                                    "name": "c"}]}]},
        )
    summary = call(factory, inventory_summary, _owner(org))
    assert summary.status_code == 200
    assert summary.data["accounts_scanned"] == 1 and summary.data["counts"]["kubernetes"] == 1


@pytest.mark.parametrize("target", ["foreign_invitee", "uninvited_user", "not_a_uuid"])
def test_removing_someone_who_is_not_invited_here_changes_and_publishes_nothing(factory, org, monkeypatch, target):
    from api.views.infrastructure import infrastructure_remove_user

    producer = MagicMock()
    monkeypatch.setattr("api.messaging.producer.producer.infra_producer", producer)
    own, foreign = _stack(org), _stack(make_org())
    user_id = {"foreign_invitee": foreign["user_id"], "uninvited_user": make_db_user().id,
               "not_a_uuid": "not-a-uuid"}[target]

    resp = call(factory, infrastructure_remove_user, _owner(org), "delete",
                infra_id=str(own["infra_id"]), user_id=str(user_id))

    assert resp.status_code == 404
    producer.publish_infrastructure_user_removed.assert_not_called()
    from api.models.infrastructure import Infrastructure
    assert Infrastructure.objects.get(id=foreign["infra_id"]).invited_users.filter(id=foreign["user_id"]).exists()
