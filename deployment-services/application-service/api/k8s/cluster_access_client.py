"""Fetches short-lived Kubernetes API access for a GKE/AKS cluster from infrastructure-service,
which alone holds the provider credential (internal/infrastructures/cluster-access/)."""
import logging

from django.conf import settings

logger = logging.getLogger(__name__)

PATH = "/api/v1/internal/infrastructures/cluster-access/"
REQUIRED = ("endpoint", "ca_data", "token", "expires_at")


class ClusterAccessError(Exception):
    pass


def fetch_cluster_access(infrastructure_id) -> dict:
    from shared.resilience.http_client import ResilientHttpClient

    client = ResilientHttpClient(
        name="InfrastructureServiceClusterAccessClient", base_url=settings.INFRASTRUCTURE_SERVICE_URL, timeout=10,
    )
    try:
        response = client.get(
            PATH, params={"infrastructure_id": str(infrastructure_id)},
            headers={"X-INTERNAL-TOKEN": settings.INTERNAL_AUTH_TOKEN}, timeout=(2, 30),
        )
    except Exception as exc:
        raise ClusterAccessError(f"infrastructure-service unreachable for cluster access: {type(exc).__name__}") from None
    try:
        body = response.json()
    except Exception:
        body = {}
    if response.status_code != 200:
        reason = body.get("error") if isinstance(body, dict) else None
        raise ClusterAccessError(reason or f"cluster access refused (HTTP {response.status_code})")
    if not isinstance(body, dict) or not all(body.get(key) for key in REQUIRED):
        raise ClusterAccessError("cluster access response was incomplete")
    if not str(body["endpoint"]).startswith("https://"):
        raise ClusterAccessError("cluster access returned a non-HTTPS endpoint")
    _check_endpoint(body["endpoint"])
    access = {key: body[key] for key in REQUIRED}
    if body.get("tls_server_name"):
        access["tls_server_name"] = str(body["tls_server_name"])
    return access


def _check_endpoint(endpoint) -> None:
    """Defence in depth: the broker already pinned a vetted address; refuse anything internal here too."""
    from shared.k8s.endpoint import (
        UnsafeEndpoint,
        allow_private_endpoints,
        parse_server,
        resolve,
    )

    try:
        host, port = parse_server(endpoint)
        resolve(host, port, allow_private=allow_private_endpoints())
    except UnsafeEndpoint as e:
        raise ClusterAccessError(f"cluster access returned an endpoint Launchpad will not dial: {e}") from None
