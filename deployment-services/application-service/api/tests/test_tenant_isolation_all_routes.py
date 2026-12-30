"""Tenant isolation on every route, driven through the real URL table.

Each route in api.urls that names an object is called, with every HTTP method its view
accepts, by an owner of a different organization. The answer must be the same 404 a
caller gets for an id that does not exist, so a foreign object is neither reachable nor
detectable. A route added without an entry here (or in NOT_TENANT_SCOPED) fails the
completeness test."""
import uuid

import pytest
from django.urls import URLPattern

from api.tests.org_authz_support import (
    add_member,
    call,
    make_org,
    make_stack,
    token_user,
)

pytestmark = pytest.mark.django_db

METHODS = ("get", "post", "put", "patch", "delete")

NOT_TENANT_SCOPED = {
    "application-github-webhook": "HMAC-signed by the per-app secret (test_github_webhook_security.py)",
    "application-source-webhook": "HMAC or shared-secret signed by the per-app secret (test_source_providers.py)",
    "source-connections": "the caller's own connections, no tenant resource (test_source_providers.py)",
    "source-repositories-all": "the caller's own tokens on every connected provider, no tenant resource (test_source_providers.py)",
    "source-repositories": "the caller's own token on the provider, no tenant resource (test_source_providers.py)",
    "source-repository-info": "the caller's own token against a URL they typed, no tenant resource (test_source_providers.py)",
    "source-connection": "the caller's own connection, no tenant resource (test_source_providers.py)",
    "repository-fix-proposals": "the caller's own token against a URL they typed, no tenant resource (test_fix_pull_requests.py)",
    "repository-fix-pull-request": "the caller's own token against a URL they typed, no tenant resource (test_fix_pull_requests.py)",
    "github-repositories": "the caller's own GitHub account, no tenant resource (test_github_repos.py)",
    "application-cron-preview": "pure function of the expression the caller typed, no tenant resource (test_background_jobs_api.py)",
    "github-repository-info": "the caller's own GitHub token against a URL they typed, no tenant resource (test_github_repos.py)",
    "custom-domain-attach": "internal S2S, X-INTERNAL-TOKEN only",
    "custom-domain-detach": "internal S2S, X-INTERNAL-TOKEN only",
    "nuke-applications": "internal S2S, X-INTERNAL-TOKEN only",
    "teardown-inventory": "internal S2S, X-INTERNAL-TOKEN only",
    "applications-for-mirror": "internal S2S, X-INTERNAL-TOKEN only",
    "health": "health probe",
    "liveness": "health probe",
    "readiness": "health probe",
    "metrics": "Prometheus scrape",
}


BUILT = {"build_id": "build-1", "build_task_id": "task-1", "status": "BUILDING"}


def _patterns():
    import api.urls

    return [p for p in api.urls.urlpatterns if isinstance(p, URLPattern)]


def _methods(pattern):
    view_class = getattr(pattern.callback, "cls", None) or getattr(pattern.callback, "view_class", None)
    return [m for m in METHODS if hasattr(view_class, m)]


def _id_kwargs(pattern):
    return sorted(pattern.pattern.converters)


ID_ROUTES = [p for p in _patterns() if _id_kwargs(p) and p.name not in NOT_TENANT_SCOPED]
CASES = [(p.name, m) for p in ID_ROUTES for m in _methods(p)]


def _deployment(app):
    from api.models.deployment import Deployment

    return Deployment.objects.create(
        application=app, image_tag="t", tag_source=Deployment.TAG_SOURCE_RESOLVED_SHA, compute_type="ecs_fargate",
        env_values_hash="0" * 64, cpu=0.25, memory=0.5, port=8080, status=Deployment.STATUS_SUCCEEDED,
        triggered_by=Deployment.TRIGGERED_BY_DEPLOY, build_id="build-1", build_task_id="task-1",
    )


def _preview_of(app):
    from datetime import timedelta

    from django.utils import timezone

    from api.models.application import Application
    from api.models.pr_preview import PullRequestPreview

    child = Application.objects.create(
        name=f"{app.name}-pr-1", user=app.user, infrastructure=app.infrastructure, organization_id=app.organization_id,
        project_remote_url=app.project_remote_url, project_branch="feature", project_commit_hash="a" * 40,
    )
    PullRequestPreview.objects.create(
        application=child, parent=app, pr_number=1, head_sha="a" * 40, expires_at=timezone.now() + timedelta(days=1),
    )
    return child


def _kwargs(pattern, app, infra, deployment):
    values = {"pk": app.id, "app_id": app.id, "infra_id": infra.id, "deployment_id": deployment.id, "fix_id": "dockerignore"}
    if "preview_id" in _id_kwargs(pattern):
        values["preview_id"] = _preview_of(app).id
    return {name: values[name] for name in _id_kwargs(pattern)}


def _missing_kwargs(pattern):
    return {name: uuid.uuid4() for name in _id_kwargs(pattern)}


def _hit(factory, pattern, method, user, kwargs):
    data = {} if method in ("post", "put", "patch") else None
    return call(factory, pattern.callback, user, method=method, data=data, **kwargs)


@pytest.fixture(autouse=True)
def fix_pull_requests_on(settings):
    settings.FIX_PULL_REQUESTS_ENABLED = True


@pytest.fixture
def org(orgs_on, schema_db):
    return make_org()


@pytest.fixture
def outsider(org):
    return token_user(org=org, account_id=add_member(org, "owner"))


def test_every_route_is_tenant_tested_or_exempt():
    names = {p.name for p in _patterns()}
    unclassified = sorted(n for n in names if n not in NOT_TENANT_SCOPED and not any(
        n == p.name for p in ID_ROUTES) and n != "application-list-create")
    assert not unclassified, f"routes with no tenant-isolation coverage: {unclassified}"
    stale = sorted(set(NOT_TENANT_SCOPED) - names)
    assert not stale, f"stale NOT_TENANT_SCOPED entries: {stale}"
    assert CASES, "no tenant-scoped routes found"


@pytest.mark.parametrize("name,method", CASES, ids=[f"{n}-{m}" for n, m in CASES])
def test_foreign_object_is_indistinguishable_from_a_missing_one(factory, org, outsider, name, method):
    pattern = next(p for p in ID_ROUTES if p.name == name)
    infra, app = make_stack(organization=make_org(), **BUILT)
    deployment = _deployment(app)

    foreign = _hit(factory, pattern, method, outsider, _kwargs(pattern, app, infra, deployment))
    missing = _hit(factory, pattern, method, outsider, _missing_kwargs(pattern))

    assert foreign.status_code == 404, f"{method.upper()} {pattern.pattern}: foreign object -> {foreign.status_code}"
    assert missing.status_code == 404, f"{method.upper()} {pattern.pattern}: missing object -> {missing.status_code}"
    assert foreign.data == missing.data


DEPLOYMENT_CASES = [(p.name, m) for p in ID_ROUTES if "deployment_id" in _id_kwargs(p) for m in _methods(p)]


@pytest.mark.parametrize("name,method", DEPLOYMENT_CASES, ids=[f"{n}-{m}" for n, m in DEPLOYMENT_CASES])
def test_foreign_deployment_under_an_own_application_is_404(factory, org, outsider, name, method):
    pattern = next(p for p in ID_ROUTES if p.name == name)
    own_infra, own_app = make_stack(organization=org)
    _, foreign_app = make_stack(organization=make_org())

    kwargs = _kwargs(pattern, own_app, own_infra, _deployment(foreign_app))
    assert _hit(factory, pattern, method, outsider, kwargs).status_code == 404


def test_list_for_a_foreign_infrastructure_matches_a_missing_one(factory, org, outsider):
    from api.views.application import ApplicationListCreateView

    foreign_infra, _ = make_stack(organization=make_org())

    def listing(infra_id):
        return call(factory, ApplicationListCreateView.as_view(), outsider,
                    path=f"/x/?infrastructure_id={infra_id}")

    foreign, missing = listing(foreign_infra.id), listing(uuid.uuid4())
    assert foreign.status_code == missing.status_code
    assert foreign.status_code == 404 or foreign.data == []
    assert foreign.data == missing.data


@pytest.mark.parametrize("name,method", CASES, ids=[f"{n}-{m}" for n, m in CASES])
def test_the_owning_orgs_owner_reaches_the_same_object(factory, org, name, method):
    pattern = next(p for p in ID_ROUTES if p.name == name)
    infra, app = make_stack(organization=org, **BUILT)
    owner = token_user(org=org, account_id=add_member(org, "owner"))

    resp = _hit(factory, pattern, method, owner, _kwargs(pattern, app, infra, _deployment(app)))
    assert resp.status_code != 404, (
        f"{method.upper()} {pattern.pattern}: the owner also gets 404 ({getattr(resp, 'data', None)}), so the isolation case proves nothing")
