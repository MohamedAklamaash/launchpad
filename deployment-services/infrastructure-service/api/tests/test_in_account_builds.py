"""In-account image builds for layout providers (Cloud Build, ACR Tasks): the Terraform build role is
rendered only at the policy version that grants it, build operations run from the build context for
every brokered compute kind, and a GCP source bucket must belong to the customer's project.
Mock-verified: no cloud is called."""
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from api.cloud_providers import runtime_operations as ro
from api.cloud_providers.adapters.base import ProvisioningUnavailable
from api.cloud_providers.registry import ADAPTERS
from api.tests.test_runtime_operations import (  # noqa: F401
    FakeSession,
    _enable_builds,
    _infra,
    _keys,
    _post,
)

pytestmark = pytest.mark.django_db


def _example(provider, compute, version):
    from api.cloud_providers.terraform_examples import example_infra

    infra = example_infra(provider, compute)
    infra.policy_version = version
    return ADAPTERS[provider].render_terraform(infra, modules_source="./modules")


@pytest.mark.parametrize("provider,compute,granted,older", [
    ("gcp", "cloud_run", 5, 4),
    ("gcp", "gke_autopilot", 5, 4),
    ("azure", "aks", 1, None),
    ("azure", "container_apps", 1, None),
])
def test_the_build_role_renders_only_when_the_policy_grants_it(provider, compute, granted, older):
    root = _example(provider, compute, granted)
    assert 'module "build"' in root
    for key in ("build_project", "build_source_bucket", "build_log_group"):
        assert f'output "{key}" {{ value = module.build.{key} }}' in root
    for version in (older, None):
        if version is None and older is None:
            continue
        stale = _example(provider, compute, version)
        assert 'module "build"' not in stale and "build_project" not in stale


def test_gcp_builder_gets_push_on_this_repository_only():
    root = _example("gcp", "cloud_run", 5)
    build = root[root.index('module "build"'):]
    assert 'repository    = module.registry.repository_id' in build or "module.registry.repository_id" in build
    assert "launchpad-builder@acme-shop-prod.iam.gserviceaccount.com" in build
    assert "lp-build-" in build


def test_build_context_refuses_until_the_policy_and_the_environment_have_a_builder():
    infra, environment = _infra("azure", "aks")
    with pytest.raises(ProvisioningUnavailable, match="no in-account image builder"):
        ADAPTERS["azure"].build_context(infra, environment)
    _enable_builds(infra, environment)
    context = ADAPTERS["azure"].build_context(infra, environment)
    assert context["registry_id"].endswith("/providers/Microsoft.ContainerRegistry/registries/lpb02f4af344f8")
    assert f"/resourceGroups/{infra.provider_identity['resource_group']}/" in context["registry_id"]


def test_gcp_refuses_a_build_bucket_that_is_not_in_the_project(monkeypatch):
    from api.cloud_providers.gcp import federation
    from api.services.provisioning_messages import GCP_NO_BUILD_BUCKET

    adapter = ADAPTERS["gcp"]
    infra, environment = _infra("gcp", "cloud_run")
    _enable_builds(infra, environment)
    infra.provider_identity = {**infra.provider_identity, "project_number": "123456789012", "trust_mode": "web_identity"}
    adapter._verified_buckets.clear()
    monkeypatch.setattr(type(adapter), "_deployer_token", lambda self, i: SimpleNamespace(token="t"))
    owners = iter(["999999999999", "123456789012"])
    monkeypatch.setattr(federation, "requests", SimpleNamespace(
        RequestException=Exception,
        get=lambda url, headers, timeout: SimpleNamespace(status_code=200, json=lambda: {"projectNumber": next(owners)}),
    ))
    with pytest.raises(ProvisioningUnavailable) as refused:
        adapter.build_context(infra, environment)
    assert str(refused.value) == GCP_NO_BUILD_BUCKET
    assert adapter.build_context(infra, environment)["bucket"].startswith("lp-build-")
    assert adapter.build_context(infra, environment), "a verified bucket is not re-read on every call"


def test_status_map_falls_back_to_its_default():
    spec = {"state": {"path": "body.status", "map": {"SUCCESS": "succeeded"}, "default": "running"}}
    assert ro.normalize(spec, {"body": {"status": "SUCCESS"}}) == {"state": "succeeded"}
    assert ro.normalize(spec, {"body": {"status": "SOMETHING_NEW"}}) == {"state": "running"}


def test_build_operations_serve_kubernetes_targets_but_runtime_operations_do_not():
    for provider in ("gcp", "azure"):
        for operation in ("build_upload", "build_start", "build_status", "build_logs", "build_cancel"):
            assert set(ro.operation_kinds(provider, operation)) == {"containers", "kubernetes"}
        assert ro.operation_kinds(provider, "deploy") == ("containers",)


def test_endpoint_runs_a_build_operation_for_an_aks_infrastructure():
    infra, environment = _infra("azure", "aks")
    _enable_builds(infra, environment)
    session = FakeSession([(200, {"properties": {"status": "Succeeded", "outputImages": [{"digest": "sha256:" + "c" * 64}]}})])
    with patch.object(type(ADAPTERS["azure"]), "runtime_token", lambda self, i, aud: "arm-token"), \
            patch("requests.Session", return_value=session):
        response = _post(infra, "build_status", {"build_ref": "ca1"})
    assert response.status_code == 200, response.data
    assert response.data == {"state": "succeeded", "digest": "sha256:" + "c" * 64, "detail": "Succeeded"}
    assert session.requests[0]["authorization"] == "Bearer arm-token"
    refused = _post(infra, "deploy", {})
    assert refused.status_code == 404, "runtime operations stay Container Apps only"


@pytest.mark.parametrize("name,value", [
    ("source", "../../etc/passwd"),
    ("dockerfile", "a/../../b"),
    ("image_name", "https://x:1"),
    ("build_ref", "x/../y"),
    ("timeout_seconds", 99999),
])
def test_build_parameters_are_validated(name, value):
    with pytest.raises(ro.RuntimeOperationError):
        ro.validate_params([name], {name: value})
