"""ClusterOps (byo/ops.py): the namespace-scoped operations bring-your-own teardown runs, over a raw
REST transport (direct today, the in-cluster agent later), and the direct transport's vetted path
(SSRF pin, verified TLS, timeouts)."""
import re

import pytest
from api.tests.test_byo_kubernetes import (  # noqa: F401
    TOKEN,
    _env,
    _onboarded,
    _resolver,
)
from kubernetes.client.rest import ApiException

pytestmark = pytest.mark.django_db


class _Transport:
    def __init__(self, routes=None):
        self.routes = routes or {}
        self.calls = []

    def request(self, method, path, params=None, body=None):
        self.calls.append((method, path, body))
        return self.routes.get((method, path), (404, {"kind": "Status"}))


def _ops(routes=None):
    from api.cloud_providers.byo.ops import ClusterOps

    transport = _Transport(routes)
    return ClusterOps(transport, "launchpad"), transport


SERVICES = "/api/v1/namespaces/launchpad/services"
CLAIMS = "/api/v1/namespaces/launchpad/persistentvolumeclaims"


def test_paths_come_from_group_and_version():
    from api.cloud_providers.byo.ops import collection_path

    assert collection_path("services", "lp") == "/api/v1/namespaces/lp/services"
    assert collection_path("deployments", "lp") == "/apis/apps/v1/namespaces/lp/deployments"
    assert collection_path("horizontalpodautoscalers", "lp") == "/apis/autoscaling/v2/namespaces/lp/horizontalpodautoscalers"
    assert collection_path("ingresses", "lp") == "/apis/networking.k8s.io/v1/namespaces/lp/ingresses"


def test_list_maps_services_and_claims():
    ops, _ = _ops({
        ("GET", SERVICES): (200, {"items": [{
            "metadata": {"name": "web-public", "finalizers": ["service.kubernetes.io/load-balancer-cleanup"]},
            "spec": {"type": "LoadBalancer"}}]}),
        ("GET", CLAIMS): (200, {"items": [{
            "metadata": {"name": "data", "labels": {"launchpad.dev/managed": "true"}, "deletionTimestamp": "x",
                         "ownerReferences": [{"kind": "ServiceAccount", "name": "launchpad-deployer"}]},
            "spec": {"resources": {"requests": {"storage": "10Gi"}}, "volumeName": "pv-1"},
            "status": {"phase": "Bound"}}]}),
        ("GET", f"{SERVICES}/web-public"): (200, {"metadata": {"name": "web-public"}, "spec": {"type": "LoadBalancer"}}),
    })
    [service] = ops.list("services")
    assert (service.name, service.service_type, service.finalizers) == (
        "web-public", "LoadBalancer", ("service.kubernetes.io/load-balancer-cleanup",))
    [claim] = ops.list("persistentvolumeclaims")
    assert (claim.storage, claim.volume_name, claim.phase, claim.terminating, claim.owners) == (
        "10Gi", "pv-1", "Bound", True, ("ServiceAccount/launchpad-deployer",))
    assert ops.get("services", "web-public").service_type == "LoadBalancer"
    assert ops.get("services", "gone") is None


def test_delete_is_idempotent_and_background_propagated():
    path = "/apis/apps/v1/namespaces/launchpad/deployments/web"
    ops, transport = _ops({("DELETE", path): (200, {"kind": "Status"})})
    assert ops.delete("deployments", "web") == "deleted"
    assert transport.calls[-1][2]["propagationPolicy"] == "Background"
    assert ops.delete("deployments", "other") == "absent"


def test_errors_are_fixed_messages():
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.byo.ops import Forbidden
    from api.services import provisioning_messages as msg

    ops, _ = _ops({("GET", CLAIMS): (403, {}), ("GET", SERVICES): (401, {}),
                   ("GET", "/api/v1/namespaces/launchpad/configmaps"): (500, {"message": "secret upstream detail"})})
    with pytest.raises(Forbidden) as caught:
        ops.list("persistentvolumeclaims")
    assert (caught.value.verb, caught.value.kind) == ("list", "persistentvolumeclaims")
    with pytest.raises(ProvisioningUnavailable, match=re.escape(msg.BYO_TOKEN_REJECTED)):
        ops.list("services")
    with pytest.raises(ProvisioningUnavailable, match="HTTP 500") as caught:
        ops.list("configmaps")
    assert "secret upstream detail" not in str(caught.value)


def test_credential_accepted_is_false_only_on_401():
    from api.cloud_providers.adapters.base import ProvisioningUnavailable

    review = ("POST", "/apis/authorization.k8s.io/v1/selfsubjectaccessreviews")
    assert _ops({review: (201, {})})[0].credential_accepted() is True
    assert _ops({review: (401, {})})[0].credential_accepted() is False
    with pytest.raises(ProvisioningUnavailable):
        _ops({review: (503, {})})[0].credential_accepted()


@pytest.mark.parametrize("kind", ["secrets", "namespaces", "roles", "persistentvolumes", "clusterroles"])
def test_kinds_outside_the_port_are_refused(kind):
    ops, transport = _ops()
    with pytest.raises(ValueError):
        ops.list(kind)
    assert transport.calls == []


def test_direct_transport_returns_4xx_as_status_and_maps_network_failures():
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.byo.ops import _DirectTransport
    from api.services import provisioning_messages as msg
    from urllib3.exceptions import MaxRetryError, SSLError

    class _Api:
        def __init__(self, outcome):
            self.outcome = outcome

        def call_api(self, *args, **kwargs):
            assert kwargs["auth_settings"] == ["BearerToken"]
            if isinstance(self.outcome, Exception):
                raise self.outcome
            return self.outcome

    class _Response:
        status, data = 200, b'{"items": []}'

    assert _DirectTransport(_Api(_Response())).request("GET", SERVICES) == (200, {"items": []})
    forbidden = ApiException(status=403)
    forbidden.body = b'{"reason": "Forbidden"}'
    assert _DirectTransport(_Api(forbidden)).request("GET", SERVICES) == (403, {"reason": "Forbidden"})
    with pytest.raises(ProvisioningUnavailable, match=re.escape(msg.BYO_TLS_FAILED)):
        _DirectTransport(_Api(MaxRetryError(None, "/", SSLError("bad cert")))).request("GET", SERVICES)
    with pytest.raises(ProvisioningUnavailable, match=re.escape(msg.BYO_UNREACHABLE)):
        _DirectTransport(_Api(ConnectionRefusedError())).request("GET", SERVICES)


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
