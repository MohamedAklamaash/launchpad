"""The namespace-scoped operations bring-your-own teardown needs, independent of how Launchpad
reaches the cluster.

`ClusterOps` is the port: list, get and delete objects of one kind in the infrastructure's
namespace, and ask whether the cluster still accepts Launchpad's credential. Kinds are the plural
resource names of byo/policy.json, so the port can never ask for more than the Role grants.

It speaks raw Kubernetes REST through a transport, `request(method, path, params=None, body=None)
-> (status, json dict)`, with 4xx returned as a status and only unreachable/TLS/credential failures
raised (as ProvisioningUnavailable with the fixed provisioning_messages). The direct transport
reaches the API server over the vetted path of onboarding and deploys (cluster.access: an address
pinned after the SSRF check, TLS verified against the reported CA, connect/read timeouts, no
redirects); the in-cluster agent provides the same `request` over its command channel.
"""
from __future__ import annotations

import json
import ssl
from contextlib import contextmanager
from dataclasses import dataclass, field

from api.cloud_providers.adapters.base import ProvisioningUnavailable
from api.services import provisioning_messages as msg

# plural -> (API group, version). Every kind is namespaced.
KINDS = {
    "deployments": ("apps", "v1"),
    "statefulsets": ("apps", "v1"),
    "daemonsets": ("apps", "v1"),
    "cronjobs": ("batch", "v1"),
    "jobs": ("batch", "v1"),
    "horizontalpodautoscalers": ("autoscaling", "v2"),
    "ingresses": ("networking.k8s.io", "v1"),
    "networkpolicies": ("networking.k8s.io", "v1"),
    "services": ("", "v1"),
    "persistentvolumeclaims": ("", "v1"),
    "configmaps": ("", "v1"),
    "pods": ("", "v1"),
    "serviceaccounts": ("", "v1"),
}


class Forbidden(Exception):
    """The Role does not allow this call (a cluster still on an older policy version)."""

    def __init__(self, verb: str, kind: str):
        super().__init__(f"{verb} {kind}")
        self.verb = verb
        self.kind = kind


@dataclass(frozen=True)
class ClusterObject:
    kind: str
    name: str
    labels: dict = field(default_factory=dict)
    finalizers: tuple = ()
    terminating: bool = False
    owners: tuple = ()  # ("ServiceAccount/launchpad-deployer", ...) from ownerReferences
    service_type: str = ""
    storage: str = ""
    volume_name: str = ""
    phase: str = ""


def _check_kind(kind: str) -> None:
    if kind not in KINDS:
        raise ValueError(f"unknown Kubernetes kind {kind!r}; expected one of {sorted(KINDS)}")


def collection_path(kind: str, namespace: str) -> str:
    _check_kind(kind)
    group, version = KINDS[kind]
    prefix = f"/api/{version}" if not group else f"/apis/{group}/{version}"
    return f"{prefix}/namespaces/{namespace}/{kind}"


def to_object(kind: str, item: dict) -> ClusterObject:
    meta = item.get("metadata") or {}
    spec = item.get("spec") or {}
    status = item.get("status") or {}
    return ClusterObject(
        kind=kind,
        name=meta.get("name", ""),
        labels=dict(meta.get("labels") or {}),
        finalizers=tuple(meta.get("finalizers") or ()),
        terminating=bool(meta.get("deletionTimestamp")),
        owners=tuple(f"{o.get('kind')}/{o.get('name')}" for o in meta.get("ownerReferences") or ()),
        service_type=str(spec.get("type") or "") if kind == "services" else "",
        storage=str(((spec.get("resources") or {}).get("requests") or {}).get("storage") or "")
        if kind == "persistentvolumeclaims" else "",
        volume_name=str(spec.get("volumeName") or "") if kind == "persistentvolumeclaims" else "",
        phase=str(status.get("phase") or "") if kind in ("persistentvolumeclaims", "pods") else "",
    )


class ClusterOps:
    def __init__(self, transport, namespace: str):
        self.transport = transport
        self.namespace = namespace

    def _request(self, verb, kind, method, path, params=None, body=None):
        status, payload = self.transport.request(method, path, params=params, body=body)
        if status == 401:
            raise ProvisioningUnavailable(msg.BYO_TOKEN_REJECTED)
        if status == 403:
            raise Forbidden(verb, kind)
        if status == 404:
            return None
        if status >= 400:
            raise ProvisioningUnavailable(msg.byo_api_error(status))
        return payload or {}

    def list(self, kind: str) -> list[ClusterObject]:
        payload = self._request("list", kind, "GET", collection_path(kind, self.namespace))
        return [to_object(kind, item) for item in (payload or {}).get("items") or ()]

    def get(self, kind: str, name: str) -> ClusterObject | None:
        payload = self._request("get", kind, "GET", f"{collection_path(kind, self.namespace)}/{name}")
        return to_object(kind, payload) if payload is not None else None

    def delete(self, kind: str, name: str) -> str:
        """'deleted' (accepted; it may still be finalizing) or 'absent'."""
        body = {"kind": "DeleteOptions", "apiVersion": "v1", "propagationPolicy": "Background"}
        result = self._request("delete", kind, "DELETE", f"{collection_path(kind, self.namespace)}/{name}", body=body)
        return "absent" if result is None else "deleted"

    def credential_accepted(self) -> bool:
        """False only when the API server rejects Launchpad's credential (HTTP 401): the proof
        that access was revoked. Any other failure raises."""
        review = {
            "kind": "SelfSubjectAccessReview", "apiVersion": "authorization.k8s.io/v1",
            "spec": {"resourceAttributes": {"namespace": self.namespace, "resource": "pods", "verb": "list"}},
        }
        status, _ = self.transport.request(
            "POST", "/apis/authorization.k8s.io/v1/selfsubjectaccessreviews", body=review)
        if status == 401:
            return False
        if status >= 400:
            raise ProvisioningUnavailable(msg.byo_api_error(status))
        return True


class _DirectTransport:
    """Raw REST over the kubernetes ApiClient that k8s_api_client configured (pinned address,
    verified TLS, timeouts, no redirects). Superseded by byo/transport.py's DirectTransport."""

    def __init__(self, api_client):
        self.api_client = api_client

    def request(self, method, path, params=None, body=None):
        from kubernetes.client.rest import ApiException
        from urllib3.exceptions import HTTPError, MaxRetryError, SSLError

        try:
            response = self.api_client.call_api(
                path, method, query_params=list((params or {}).items()), body=body,
                header_params={"Accept": "application/json", "Content-Type": "application/json"},
                auth_settings=["BearerToken"], _preload_content=False, _return_http_data_only=True,
            )
            return response.status, _json(response.data)
        except ApiException as e:
            return e.status or 0, _json(e.body)
        except (HTTPError, OSError) as e:
            cause = e.reason if isinstance(e, MaxRetryError) else e
            if isinstance(cause, SSLError | ssl.SSLError):
                raise ProvisioningUnavailable(msg.BYO_TLS_FAILED) from None
            raise ProvisioningUnavailable(msg.BYO_UNREACHABLE) from None


def _json(data) -> dict:
    try:
        value = json.loads(data or b"{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


@contextmanager
def direct_ops(infra):
    """ClusterOps over the sealed token, through the vetted, pinned, TLS-verified path."""
    from api.cloud_providers.byo import cluster
    from api.common.envs.application import app_config
    from shared.k8s.client import k8s_api_client

    reached = cluster.access(infra)
    with k8s_api_client(
        infra, app_config.mode, endpoint=reached["endpoint"], ca_data=reached["ca_data"],
        token=reached["token"], tls_server_name=reached["tls_server_name"],
    ) as api:
        yield ClusterOps(_DirectTransport(api), infra.provider_identity["namespace"])
