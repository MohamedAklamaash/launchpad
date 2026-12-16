"""Which builder runs a build, from data alone: demo mode simulates; a provider's in-account
build service runs once the environment carries its outputs; the legacy platform builder
only behind its flag; otherwise a refusal the customer can act on. Log reads route by the
build_task_id prefix the builder wrote."""
from types import SimpleNamespace

import pytest
from shared.cloud_catalog import PROVIDERS

from api.builds import registry
from api.builds.port import MOCK_TASK_ID_PREFIX, BuildError

PROD = SimpleNamespace(mode="prod")
DEV = SimpleNamespace(mode="dev")


@pytest.fixture(autouse=True)
def prod_mode(monkeypatch, settings):
    monkeypatch.setattr(registry, "app_config", PROD)
    settings.LEGACY_PLATFORM_BUILDER_ENABLED = False


def _infra(provider="aws"):
    return SimpleNamespace(cloud_provider=provider)


def _env(build_project=None, build_source_bucket="infra-x-build-src-123456789012"):
    return SimpleNamespace(build_project=build_project, build_source_bucket=build_source_bucket)


def test_demo_mode_always_simulates(monkeypatch):
    monkeypatch.setattr(registry, "app_config", DEV)
    for provider in PROVIDERS:
        assert registry.select_backend(_infra(provider), _env()).id == "simulated"


def test_aws_with_build_outputs_builds_in_its_own_account():
    assert registry.select_backend(_infra(), _env("infra-x-build")).id == "codebuild"


def test_aws_without_build_outputs_asks_for_a_policy_refresh():
    with pytest.raises(BuildError, match="Refresh policy"):
        registry.select_backend(_infra(), _env())


def test_the_legacy_platform_builder_runs_only_behind_its_flag(settings):
    settings.LEGACY_PLATFORM_BUILDER_ENABLED = True
    assert registry.select_backend(_infra(), _env()).id == "platform_kaniko"
    assert registry.select_backend(_infra("gcp"), _env()).id == "platform_kaniko"
    assert registry.select_backend(_infra(), _env("infra-x-build")).id == "codebuild"


def test_a_cluster_the_customer_brings_builds_inside_itself_without_provisioned_outputs(settings):
    """BYO needs no build project or bucket: a BuildKit Job runs in the app namespace, legacy flag or not."""
    assert registry.select_backend(_infra("byo"), _env()).id == "in_cluster_buildkit"
    settings.LEGACY_PLATFORM_BUILDER_ENABLED = True
    assert registry.select_backend(_infra("byo"), _env()).id == "in_cluster_buildkit"


def test_a_provider_without_a_build_service_is_refused():
    with pytest.raises(BuildError, match="not available yet"):
        registry.select_backend(_infra("nope"), _env("something"))


@pytest.mark.parametrize("provider,service", [("gcp", "cloud_build"), ("azure", "acr_tasks")])
def test_gcp_and_azure_build_in_their_own_account_once_the_environment_has_a_builder(provider, service):
    assert registry.select_backend(_infra(provider), _env("projects/p/locations/r")).id == service
    with pytest.raises(BuildError, match="Refresh policy"):
        registry.select_backend(_infra(provider), _env())


def test_every_catalog_build_service_is_a_registered_backend():
    implemented = set(registry._backends())
    for provider in PROVIDERS.values():
        assert provider.build_service in implemented | {""}


@pytest.mark.parametrize("task_ref,backend", [
    (f"{MOCK_TASK_ID_PREFIX}abc", "simulated"),
    ("cb:0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0", "codebuild"),
    ("0123456789abcdef0123456789abcdef", "platform_kaniko"),
    ("cloud_build:6f0b6d0e-5c1a-4b2e-9f3d-1a2b3c4d5e6f", "cloud_build"),
    ("acr_tasks:ca1", "acr_tasks"),
])
def test_log_reads_route_by_the_task_prefix_the_builder_wrote(task_ref, backend):
    assert registry.backend_for_task(task_ref).id == backend
    assert registry.is_simulated_task(task_ref) is (backend == "simulated")


def test_start_refuses_a_bad_sha_before_touching_anything(monkeypatch):
    monkeypatch.setattr(registry, "_environment_for", lambda _i: pytest.fail("looked up the environment"))
    with pytest.raises(BuildError, match="40 lowercase hex"):
        registry.start_build(SimpleNamespace(name="a"), _infra(), "HEAD")


def test_a_partly_mirrored_environment_is_not_treated_as_provisioned():
    with pytest.raises(BuildError, match="Refresh policy"):
        registry.select_backend(_infra(), _env("infra-x-build", build_source_bucket=None))


def test_an_old_platform_build_reads_as_unavailable_not_as_an_error(monkeypatch):
    import aws.platform_builder as pb_mod
    from shared.mode import PlatformAwsNotConfigured

    from api.builds.port import BuildLogsUnavailable

    monkeypatch.setattr(pb_mod, "launcher_session_for_read", lambda **_: (_ for _ in ()).throw(PlatformAwsNotConfigured()))
    with pytest.raises(BuildLogsUnavailable):
        registry.log_source(SimpleNamespace(), "0123456789abcdef0123456789abcdef", config=None)
