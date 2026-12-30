"""The dashboard reads this to decide which compute targets to offer, so it must track
EKS_ENABLED exactly — the flag is enforced at create and at provision dispatch, and an
option the server will reject should never be selectable."""
import pytest
from api.views.capabilities import list_capabilities
from rest_framework.test import APIRequestFactory, force_authenticate


def _compute_types(settings_obj, eks_enabled, user):
    settings_obj.EKS_ENABLED = eks_enabled
    request = APIRequestFactory().get("/api/v1/capabilities/")
    force_authenticate(request, user=user)
    response = list_capabilities(request)
    assert response.status_code == 200
    return {entry["value"]: entry["enabled"] for entry in response.data["compute_types"]}


@pytest.fixture
def user(db):
    import uuid

    from api.models.user import User

    return User.objects.create(
        id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@example.com", user_name="t", role="super_admin",
    )


def test_eks_is_offered_when_enabled(settings, user):
    assert _compute_types(settings, True, user) == {"ecs_fargate": True, "eks": True}


def test_eks_is_not_offered_when_disabled(settings, user):
    assert _compute_types(settings, False, user) == {"ecs_fargate": True, "eks": False}


def test_ecs_is_always_offered(settings, user):
    for flag in (True, False):
        assert _compute_types(settings, flag, user)["ecs_fargate"] is True


def _demo_mode(settings_obj, demo, user):
    settings_obj.DEMO_MODE = demo
    request = APIRequestFactory().get("/api/v1/capabilities/")
    force_authenticate(request, user=user)
    return list_capabilities(request).data["demo_mode"]


def test_demo_mode_is_reported_when_dev_mode(settings, user):
    assert _demo_mode(settings, True, user) is True


def test_demo_mode_is_off_in_prod_mode(settings, user):
    assert _demo_mode(settings, False, user) is False


def test_capabilities_is_not_auth_exempt(settings):
    """A platform-configuration read must not be reachable anonymously the way the static
    AWS region list is."""
    exempt = list(getattr(settings, "INTERNAL_AUTH_EXEMPT_PATHS", []))
    exempt += list(getattr(settings, "INTERNAL_AUTH_EXEMPT_PREFIXES", []))
    assert not any("capabilities" in path for path in exempt)


@pytest.mark.parametrize("flag", [True, False])
def test_preview_deployments_flag_is_reported(settings, user, flag):
    settings.PREVIEW_DEPLOYMENTS_ENABLED = flag
    request = APIRequestFactory().get("/api/v1/capabilities/")
    force_authenticate(request, user=user)
    assert list_capabilities(request).data["preview_deployments"] is flag

@pytest.mark.parametrize("flag", [True, False])
def test_fix_pull_requests_flag_is_reported(settings, user, flag):
    settings.FIX_PULL_REQUESTS_ENABLED = flag
    request = APIRequestFactory().get("/api/v1/capabilities/")
    force_authenticate(request, user=user)
    assert list_capabilities(request).data["fix_pull_requests"] is flag


def _source_providers(user):
    request = APIRequestFactory().get("/api/v1/capabilities/")
    force_authenticate(request, user=user)
    return list_capabilities(request).data["source_providers"]


def test_source_providers_are_github_only_while_the_flag_is_off(settings, user):
    settings.SOURCE_PROVIDERS_ENABLED = False
    assert [p["id"] for p in _source_providers(user)] == ["github"]


def test_gitlab_and_bitbucket_gain_a_sign_in_connection_beside_the_token_when_their_sign_in_is_on(settings, user, monkeypatch):
    settings.SOURCE_PROVIDERS_ENABLED = True
    monkeypatch.setenv("GITLAB_SIGNIN_ENABLED", "true")
    providers = {p["id"]: p for p in _source_providers(user)}

    assert providers["gitlab"]["oauth"] == {"path": "/api/user/oauth/gitlab/link"}
    assert providers["gitlab"]["connect"] is not None
    assert providers["bitbucket"]["oauth"] is None


def test_source_providers_lists_gitlab_and_bitbucket_with_their_token_help_when_on(settings, user, monkeypatch):
    settings.SOURCE_PROVIDERS_ENABLED = True
    monkeypatch.delenv("GITLAB_SIGNIN_ENABLED", raising=False)
    monkeypatch.delenv("BITBUCKET_SIGNIN_ENABLED", raising=False)
    providers = {p["id"]: p for p in _source_providers(user)}

    assert list(providers) == ["github", "gitlab", "bitbucket"]
    assert providers["github"]["connect"] is None
    assert providers["github"]["oauth"] == {"path": "/api/user/github/link"}
    assert providers["gitlab"]["oauth"] is None and providers["bitbucket"]["oauth"] is None
    assert providers["gitlab"]["connect"]["scopes"] == ["read_api", "read_repository"]
    assert providers["gitlab"]["connect"]["supports_base_url"] is True
    assert providers["bitbucket"]["connect"]["token_url"].startswith("https://")
    assert providers["bitbucket"]["connect"]["supports_base_url"] is False


def _buildpacks(user):
    request = APIRequestFactory().get("/api/v1/capabilities/")
    force_authenticate(request, user=user)
    return list_capabilities(request).data["buildpacks"]


def test_buildpacks_are_off_by_default_and_list_the_verified_languages(monkeypatch, user):
    monkeypatch.delenv("BUILDPACKS_ENABLED", raising=False)
    capability = _buildpacks(user)
    assert capability["enabled"] is False
    assert [lang["label"] for lang in capability["languages"]] == ["Node.js", "Python", "Go", "Java (Maven)", "Java (Gradle)", "Ruby"]


def test_buildpacks_follow_the_platform_flag(monkeypatch, user):
    monkeypatch.setenv("BUILDPACKS_ENABLED", "true")
    assert _buildpacks(user)["enabled"] is True


def _kinds(settings_obj, enabled, user):
    settings_obj.BACKGROUND_JOBS_ENABLED = enabled
    request = APIRequestFactory().get("/api/v1/capabilities/")
    force_authenticate(request, user=user)
    data = list_capabilities(request).data
    kinds = {
        compute["id"]: compute["app_kinds"]
        for provider in data["providers"] for compute in provider["compute"]
    }
    return data["background_jobs"], kinds


def test_background_kinds_are_offered_only_on_the_targets_that_run_them(settings, user):
    flag, kinds = _kinds(settings, True, user)

    assert flag == {"enabled": True}
    runnable = {"ecs_fargate", "eks", "ec2", "byo_k8s"}
    assert {c for c, k in kinds.items() if "cron" in k and "worker" in k} == runnable
    assert all(kinds[c] == ["web"] for c in set(kinds) - runnable)


def test_with_the_flag_off_every_target_is_web_only(settings, user):
    flag, kinds = _kinds(settings, False, user)

    assert flag == {"enabled": False}
    assert set(map(tuple, kinds.values())) == {("web",)}
