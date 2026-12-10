"""Short-lived AKS API access for the Launchpad service principal (mock-verified, never run
against a real subscription: see infra/azure/README.md).

Two client-credentials tokens: one for ARM to read the cluster's user kubeconfig (server and
CA only; its user section is ignored), one for the AKS AAD server app, which is the bearer
the Kubernetes API accepts. The client secret never leaves this module.
"""
import base64
import re
import time

import requests
import yaml
from api.cloud_providers.azure.state_backend import ARM, HTTP_TIMEOUT_SECONDS
from api.services import provisioning_messages as msg

AKS_SERVER_APP_SCOPE = "6dae42f8-4368-4678-94ff-3960e28e3630/.default"
CLUSTER_API_VERSION = "2024-05-01"
AUDIENCE_SCOPES = {
    "arm": "https://management.azure.com/.default",
    "loganalytics": "https://api.loganalytics.io/.default",
    "aks": AKS_SERVER_APP_SCOPE,
}
_RESOURCE_ID = (
    r"/subscriptions/(?P<subscription>[0-9a-f-]{{36}})/resourceGroups/(?P<resource_group>[-\w.()]{{1,90}})"
    r"/providers/{kind}/(?P<name>[a-zA-Z0-9][-_a-zA-Z0-9]{{0,62}})"
)


class ClusterAccessError(Exception):
    pass


def _token(session, credentials, scope):
    response = session.post(
        f"https://login.microsoftonline.com/{credentials['ARM_TENANT_ID']}/oauth2/v2.0/token",
        data={
            "grant_type": "client_credentials",
            "client_id": credentials["ARM_CLIENT_ID"],
            "client_secret": credentials["ARM_CLIENT_SECRET"],
            "scope": scope,
        },
        timeout=HTTP_TIMEOUT_SECONDS,
    )
    if response.status_code != 200:
        raise ClusterAccessError(msg.sign_in_failed(response.status_code))
    body = response.json()
    return body["access_token"], int(body.get("expires_in", 3600))


def parse_resource_id(resource_id, kind, *, subscription_id, resource_group):
    pattern = _RESOURCE_ID.format(kind=re.escape(kind))
    match = re.fullmatch(pattern, str(resource_id or ""))
    if not match or match["subscription"] != subscription_id or match["resource_group"] != resource_group:
        raise ClusterAccessError(msg.CLUSTER_NOT_IN_SCOPE)
    return match


def parse_cluster_id(cluster_id, *, subscription_id, resource_group):
    return parse_resource_id(cluster_id, "Microsoft.ContainerService/managedClusters",
                             subscription_id=subscription_id, resource_group=resource_group)


def token_for_audience(credentials, audience, *, session=None) -> str:
    if audience not in AUDIENCE_SCOPES:
        raise ClusterAccessError(f"unknown token audience {audience!r}")
    token, _ = _token(session or requests, credentials, AUDIENCE_SCOPES[audience])
    return token


def _server_and_ca(kubeconfig_b64):
    config = yaml.safe_load(base64.b64decode(kubeconfig_b64))
    cluster = config["clusters"][0]["cluster"]
    server, ca_data = cluster["server"], cluster["certificate-authority-data"]
    if not str(server).startswith("https://"):
        raise ClusterAccessError(msg.CLUSTER_CREDENTIAL_UNREADABLE)
    return server, ca_data


def cluster_access(credentials, *, cluster_id, resource_group, session=None, clock=time.time):
    session = session or requests
    parse_cluster_id(cluster_id, subscription_id=credentials["ARM_SUBSCRIPTION_ID"], resource_group=resource_group)
    arm_token, _ = _token(session, credentials, f"{ARM}/.default")
    response = session.post(
        f"{ARM}{cluster_id}/listClusterUserCredential",
        params={"api-version": CLUSTER_API_VERSION},
        headers={"Authorization": f"Bearer {arm_token}"},
        timeout=HTTP_TIMEOUT_SECONDS,
    )
    if response.status_code != 200:
        raise ClusterAccessError(msg.cluster_credential_failed(response.status_code))
    try:
        server, ca_data = _server_and_ca(response.json()["kubeconfigs"][0]["value"])
    except (KeyError, IndexError, TypeError, ValueError, yaml.YAMLError):
        raise ClusterAccessError(msg.CLUSTER_CREDENTIAL_UNREADABLE) from None
    token, expires_in = _token(session, credentials, AKS_SERVER_APP_SCOPE)
    return {"endpoint": server, "ca_data": ca_data, "token": token, "expires_at": int(clock()) + expires_in}
