"""The namespace-scoped operations bring-your-own teardown needs, independent of how Launchpad
reaches the cluster.

`ClusterOps` is the port: list, get and delete objects of one kind in the infrastructure's
namespace, and ask whether the cluster still accepts Launchpad's credential. Kinds are the plural
resource names of byo/policy.json, so the port can never ask for more than the Role grants.

`DirectClusterOps` reaches the API server itself, over the same vetted path as onboarding and
deploys (cluster.access: an address pinned after the SSRF check, TLS verified against the reported
CA, connect/read timeouts, no redirects). An agent transport implements the same four methods over
its command channel; the adapter's `cluster_ops(infra)` picks one.
"""
from __future__ import annotations

import ssl
from contextlib import contextmanager
from dataclasses import dataclass, field

from api.cloud_providers.adapters.base import ProvisioningUnavailable
from api.services import provisioning_messages as msg

# plural -> (API class, method suffix). Every kind is namespaced.
KINDS = {
    "deployments": ("AppsV1Api", "deployment"),
    "statefulsets": ("AppsV1Api", "stateful_set"),
    "daemonsets": ("AppsV1Api", "daemon_set"),
    "cronjobs": ("BatchV1Api", "cron_job"),
    "jobs": ("BatchV1Api", "job"),
    "horizontalpodautoscalers": ("AutoscalingV2Api", "horizontal_pod_autoscaler"),
    "ingresses": ("NetworkingV1Api", "ingress"),
    "networkpolicies": ("NetworkingV1Api", "network_policy"),
    "services": ("CoreV1Api", "service"),
    "persistentvolumeclaims": ("CoreV1Api", "persistent_volume_claim"),
    "configmaps": ("CoreV1Api", "config_map"),
    "pods": ("CoreV1Api", "pod"),
    "serviceaccounts": ("CoreV1Api", "service_account"),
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
    service_type: str = ""
    storage: str = ""
    volume_name: str = ""
    phase: str = ""


class ClusterOps:
    namespace: str

    def list(self, kind: str) -> list[ClusterObject]:
        raise NotImplementedError

    def get(self, kind: str, name: str) -> ClusterObject | None:
        raise NotImplementedError

    def delete(self, kind: str, name: str) -> str:
        """'deleted' (accepted; it may still be finalizing) or 'absent'."""
        raise NotImplementedError

    def credential_accepted(self) -> bool:
        """False when the API server rejects Launchpad's credential (HTTP 401): the proof that
        access was revoked."""
        raise NotImplementedError


def _check_kind(kind: str) -> None:
    if kind not in KINDS:
        raise ValueError(f"unknown Kubernetes kind {kind!r}; expected one of {sorted(KINDS)}")


def to_object(kind: str, item) -> ClusterObject:
    meta = item.metadata
    spec = getattr(item, "spec", None)
    status = getattr(item, "status", None)
    storage = ""
    if kind == "persistentvolumeclaims" and spec is not None and spec.resources is not None:
        storage = str((spec.resources.requests or {}).get("storage") or "")
    return ClusterObject(
        kind=kind,
        name=meta.name,
        labels=dict(meta.labels or {}),
        finalizers=tuple(meta.finalizers or ()),
        terminating=meta.deletion_timestamp is not None,
        service_type=str(getattr(spec, "type", "") or "") if kind == "services" else "",
        storage=storage,
        volume_name=str(getattr(spec, "volume_name", "") or "") if kind == "persistentvolumeclaims" else "",
        phase=str(getattr(status, "phase", "") or "") if kind in ("persistentvolumeclaims", "pods") else "",
    )


class DirectClusterOps(ClusterOps):
    def __init__(self, api_client, namespace: str):
        self.api_client = api_client
        self.namespace = namespace

    def _api(self, kind):
        from kubernetes import client as k8s

        api_class, suffix = KINDS[kind]
        return getattr(k8s, api_class)(self.api_client), suffix

    def _call(self, verb, kind, fn):
        from kubernetes.client.rest import ApiException
        from urllib3.exceptions import HTTPError, MaxRetryError, SSLError

        try:
            return fn()
        except ApiException as e:
            if e.status == 404:
                return None
            if e.status == 401:
                raise ProvisioningUnavailable(msg.BYO_TOKEN_REJECTED) from None
            if e.status == 403:
                raise Forbidden(verb, kind) from None
            raise ProvisioningUnavailable(msg.byo_api_error(e.status or 0)) from None
        except (HTTPError, OSError) as e:
            cause = e.reason if isinstance(e, MaxRetryError) else e
            if isinstance(cause, SSLError | ssl.SSLError):
                raise ProvisioningUnavailable(msg.BYO_TLS_FAILED) from None
            raise ProvisioningUnavailable(msg.BYO_UNREACHABLE) from None

    def list(self, kind):
        _check_kind(kind)
        api, suffix = self._api(kind)
        result = self._call("list", kind, lambda: getattr(api, f"list_namespaced_{suffix}")(self.namespace))
        return [to_object(kind, item) for item in (result.items if result is not None else [])]

    def get(self, kind, name):
        _check_kind(kind)
        api, suffix = self._api(kind)
        item = self._call("get", kind, lambda: getattr(api, f"read_namespaced_{suffix}")(name, self.namespace))
        return to_object(kind, item) if item is not None else None

    def delete(self, kind, name):
        from kubernetes import client as k8s

        _check_kind(kind)
        api, suffix = self._api(kind)
        body = k8s.V1DeleteOptions(propagation_policy="Background")
        result = self._call(
            "delete", kind,
            lambda: getattr(api, f"delete_namespaced_{suffix}")(name, self.namespace, body=body) or True,
        )
        return "absent" if result is None else "deleted"

    def credential_accepted(self):
        from kubernetes import client as k8s

        review = k8s.V1SelfSubjectAccessReview(spec=k8s.V1SelfSubjectAccessReviewSpec(
            resource_attributes=k8s.V1ResourceAttributes(namespace=self.namespace, resource="pods", verb="list"),
        ))
        try:
            self._call("create", "selfsubjectaccessreviews",
                       lambda: k8s.AuthorizationV1Api(self.api_client).create_self_subject_access_review(review))
        except ProvisioningUnavailable as e:
            if str(e) == msg.BYO_TOKEN_REJECTED:
                return False
            raise
        return True


@contextmanager
def direct_ops(infra):
    """DirectClusterOps over the sealed token, through the vetted, pinned, TLS-verified path."""
    from api.cloud_providers.byo import cluster
    from api.common.envs.application import app_config
    from shared.k8s.client import k8s_api_client

    reached = cluster.access(infra)
    namespace = infra.provider_identity["namespace"]
    with k8s_api_client(
        infra, app_config.mode, endpoint=reached["endpoint"], ca_data=reached["ca_data"],
        token=reached["token"], tls_server_name=reached["tls_server_name"],
    ) as api:
        yield DirectClusterOps(api, namespace)
