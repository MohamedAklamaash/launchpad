"""ClusterOps (byo/ops.py): the namespace-scoped operations bring-your-own teardown runs, over the
same vetted path as onboarding (SSRF pin, verified TLS, timeouts)."""
import re
import types

import pytest
from api.tests.test_byo_kubernetes import (  # noqa: F401
    TOKEN,
    _env,
    _onboarded,
    _resolver,
)
from kubernetes.client.rest import ApiException

pytestmark = pytest.mark.django_db


def _meta(name, **extra):
    return types.SimpleNamespace(name=name, labels=extra.get("labels"), finalizers=extra.get("finalizers"),
                                 deletion_timestamp=extra.get("deletion_timestamp"))


class _FakeApi:
    """Answers list/read/delete for every kind; `errors` maps a method name to an HTTP status."""

    items: dict = {}  # noqa: RUF012
    errors: dict = {}  # noqa: RUF012
    calls: list = []  # noqa: RUF012

    def __init__(self, api_client):
        self.api_client = api_client

    def __getattr__(self, method):
        def call(*args, **kwargs):
            _FakeApi.calls.append((method, args, kwargs))
            if method in _FakeApi.errors:
                raise ApiException(status=_FakeApi.errors[method])
            if method.startswith("list_namespaced_"):
                return types.SimpleNamespace(items=_FakeApi.items.get(method.removeprefix("list_namespaced_"), []))
            if method.startswith("read_namespaced_"):
                found = [i for i in _FakeApi.items.get(method.removeprefix("read_namespaced_"), [])
                         if i.metadata.name == args[0]]
                if not found:
                    raise ApiException(status=404)
                return found[0]
            if method.startswith("delete_namespaced_"):
                return types.SimpleNamespace(status="Success")
            if method == "create_self_subject_access_review":
                return types.SimpleNamespace(status=types.SimpleNamespace(allowed=True))
            raise AssertionError(method)
        return call


@pytest.fixture
def fake_api(monkeypatch):
    _FakeApi.items, _FakeApi.errors, _FakeApi.calls = {}, {}, []
    for name in ("AppsV1Api", "BatchV1Api", "AutoscalingV2Api", "NetworkingV1Api", "CoreV1Api", "AuthorizationV1Api"):
        monkeypatch.setattr(f"kubernetes.client.{name}", _FakeApi)
    return _FakeApi


def _ops():
    from api.cloud_providers.byo.ops import DirectClusterOps

    return DirectClusterOps(object(), "launchpad")


def test_list_maps_services_and_claims(fake_api):
    fake_api.items = {
        "service": [types.SimpleNamespace(metadata=_meta("web-public", finalizers=["service.kubernetes.io/load-balancer-cleanup"]),
                                          spec=types.SimpleNamespace(type="LoadBalancer"), status=None)],
        "persistent_volume_claim": [types.SimpleNamespace(
            metadata=_meta("data", labels={"launchpad.dev/managed": "true"}),
            spec=types.SimpleNamespace(resources=types.SimpleNamespace(requests={"storage": "10Gi"}), volume_name="pv-1"),
            status=types.SimpleNamespace(phase="Bound"))],
    }
    ops = _ops()
    [service] = ops.list("services")
    assert (service.name, service.service_type, service.finalizers) == (
        "web-public", "LoadBalancer", ("service.kubernetes.io/load-balancer-cleanup",))
    [claim] = ops.list("persistentvolumeclaims")
    assert (claim.storage, claim.volume_name, claim.phase, claim.labels) == (
        "10Gi", "pv-1", "Bound", {"launchpad.dev/managed": "true"})
    assert ops.get("services", "web-public").name == "web-public"
    assert ops.get("services", "gone") is None


def test_delete_is_idempotent_and_background_propagated(fake_api):
    ops = _ops()
    assert ops.delete("deployments", "web") == "deleted"
    method, args, kwargs = fake_api.calls[-1]
    assert method == "delete_namespaced_deployment" and args == ("web", "launchpad")
    assert kwargs["body"].propagation_policy == "Background"
    fake_api.errors = {"delete_namespaced_deployment": 404}
    assert ops.delete("deployments", "web") == "absent"


def test_errors_are_fixed_messages(fake_api):
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.byo.ops import Forbidden
    from api.services import provisioning_messages as msg

    ops = _ops()
    fake_api.errors = {"list_namespaced_persistent_volume_claim": 403}
    with pytest.raises(Forbidden) as caught:
        ops.list("persistentvolumeclaims")
    assert (caught.value.verb, caught.value.kind) == ("list", "persistentvolumeclaims")
    fake_api.errors = {"list_namespaced_service": 401}
    with pytest.raises(ProvisioningUnavailable, match=re.escape(msg.BYO_TOKEN_REJECTED)):
        ops.list("services")
    fake_api.errors = {"list_namespaced_service": 500}
    with pytest.raises(ProvisioningUnavailable, match="HTTP 500"):
        ops.list("services")


def test_credential_accepted_is_false_only_on_401(fake_api):
    ops = _ops()
    assert ops.credential_accepted() is True
    fake_api.errors = {"create_self_subject_access_review": 401}
    assert ops.credential_accepted() is False
    from api.cloud_providers.adapters.base import ProvisioningUnavailable

    fake_api.errors = {"create_self_subject_access_review": 503}
    with pytest.raises(ProvisioningUnavailable):
        ops.credential_accepted()


@pytest.mark.parametrize("kind", ["secrets", "namespaces", "roles", "persistentvolumes", "clusterroles"])
def test_kinds_outside_the_port_are_refused(fake_api, kind):
    with pytest.raises(ValueError):
        _ops().list(kind)
    assert fake_api.calls == []


def test_every_kind_is_granted_by_the_policy():
    from api.cloud_providers.byo import policy_data
    from api.cloud_providers.byo.ops import KINDS

    granted = {(resource, verb) for rule in policy_data.rules() for resource in rule["resources"] for verb in rule["verbs"]}
    for kind in KINDS:
        if kind == "serviceaccounts":
            assert ("serviceaccounts", "delete") in granted
            continue
        assert (kind, "list") in granted and (kind, "get") in granted, kind
        if kind != "pods":
            assert (kind, "delete") in granted, kind


def test_direct_ops_dials_the_pinned_address_with_the_reported_ca(monkeypatch):
    from api.cloud_providers.registry import adapter_for

    infra = _onboarded()
    seen = {}

    class _Client:
        def __init__(self, infra, mode, **kwargs):
            seen.update(kwargs)

        def __enter__(self):
            return object()

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr("shared.k8s.client.k8s_api_client", _Client)
    with adapter_for("byo").cluster_ops(infra) as ops:
        assert ops.namespace == "launchpad"
    assert seen["endpoint"] == "https://203.0.113.10:6443"
    assert seen["tls_server_name"] == "k8s.acme.example"
    assert seen["token"] == TOKEN and seen["ca_data"] == infra.provider_identity["ca_data"]


@pytest.mark.parametrize("address", ["169.254.169.254", "10.0.0.5", "127.0.0.1", "fd00::1"])
def test_direct_ops_refuses_an_api_server_that_now_resolves_inside(monkeypatch, address):
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.registry import adapter_for

    infra = _onboarded()
    monkeypatch.setattr("socket.getaddrinfo", _resolver(address))
    dialled = []
    monkeypatch.setattr("shared.k8s.client.k8s_api_client", lambda *a, **k: dialled.append(k))
    with pytest.raises(ProvisioningUnavailable, match="address was refused"), adapter_for("byo").cluster_ops(infra):
        pass
    assert dialled == []
