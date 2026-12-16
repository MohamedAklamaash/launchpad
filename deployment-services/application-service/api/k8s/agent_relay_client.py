"""A Kubernetes API client whose every call travels through infrastructure-service's agent relay
(POST internal/infrastructures/agent-relay/) to the in-cluster agent of a bring-your-own cluster
Launchpad cannot dial. The `kubernetes` client's HTTP layer is swapped for a relay call, so the
deployer, logs, metrics, sleep and wake run unchanged; this side holds no credential and never
learns the API server's address.
"""
import json
import logging
from contextlib import contextmanager

from django.conf import settings
from kubernetes import client as kubernetes_client
from kubernetes.client.rest import ApiException
from shared.k8s.client import _enforce_mock_real_gate, install_redaction_filter

logger = logging.getLogger(__name__)

RELAY_PATH = "/api/v1/internal/infrastructures/agent-relay/"
# Never dialled: the kubernetes client needs a host to build URLs; the relay sees only the path.
RELAY_HOST = "https://agent-relay.launchpad.invalid"
DEFAULT_CALL_TIMEOUT = 60
MAX_CALL_TIMEOUT = 900


class AgentRelayError(Exception):
    code = "k8s_agent_relay"


class _RelayResponse:
    """What kubernetes.client.rest.RESTResponse offers to ApiClient.deserialize."""

    def __init__(self, status: int, body: dict):
        self.status = status
        self.reason = ""
        self.data = json.dumps(body).encode()
        self._headers = {"content-type": "application/json"}

    def getheaders(self):
        return self._headers

    def getheader(self, name, default=None):
        return self._headers.get(name.lower(), default)


class AgentRelayRestClient:
    """Stands in for kubernetes.client.rest.RESTClientObject: method + path + query + body in, the
    cluster's status and JSON body out, through one relay request per call."""

    def __init__(self, infrastructure_id, *, timeout=DEFAULT_CALL_TIMEOUT):
        self.infrastructure_id = str(infrastructure_id)
        self.timeout = timeout

    def request(self, method, url, query_params=None, headers=None, body=None, post_params=None,
                _preload_content=True, _request_timeout=None):
        from shared.resilience.http_client import ResilientHttpClient

        if not url.startswith(RELAY_HOST):
            raise AgentRelayError("the agent relay only serves the virtual API server host")
        path = url[len(RELAY_HOST):] or "/"
        params = {str(k): str(v) for k, v in (query_params or [])}
        timeout = min(MAX_CALL_TIMEOUT, max(1, int(_timeout_seconds(_request_timeout) or self.timeout)))
        client = ResilientHttpClient(
            name="InfrastructureServiceAgentRelayClient", base_url=settings.INFRASTRUCTURE_SERVICE_URL,
            timeout=timeout + 10,
        )
        payload = {"infrastructure_id": self.infrastructure_id, "method": method.upper(), "path": path,
                   "params": params, "body": body, "timeout": timeout}
        try:
            response = client.post(RELAY_PATH, json=payload, headers={"X-INTERNAL-TOKEN": settings.INTERNAL_AUTH_TOKEN},
                                   timeout=(2, timeout + 10))
        except Exception as exc:
            raise AgentRelayError(f"infrastructure-service unreachable for the agent relay: {type(exc).__name__}") from None
        try:
            answer = response.json()
        except Exception:
            answer = {}
        if response.status_code != 200:
            reason = answer.get("error") if isinstance(answer, dict) else None
            raise AgentRelayError(reason or f"agent relay refused (HTTP {response.status_code})")
        status = int(answer.get("status") or 0)
        cluster_body = answer.get("body") if isinstance(answer.get("body"), dict) else {}
        relayed = _RelayResponse(status, cluster_body)
        if not 200 <= status <= 299:
            raise ApiException(http_resp=relayed)
        return relayed

    def GET(self, url, headers=None, query_params=None, _preload_content=True, _request_timeout=None):
        return self.request("GET", url, query_params=query_params, headers=headers, _request_timeout=_request_timeout)

    def HEAD(self, url, headers=None, query_params=None, _preload_content=True, _request_timeout=None):
        return self.request("HEAD", url, query_params=query_params, headers=headers, _request_timeout=_request_timeout)

    def OPTIONS(self, url, headers=None, query_params=None, post_params=None, body=None, _preload_content=True,
                _request_timeout=None):
        return self.request("OPTIONS", url, query_params=query_params, headers=headers, body=body,
                            _request_timeout=_request_timeout)

    def DELETE(self, url, headers=None, query_params=None, body=None, _preload_content=True, _request_timeout=None):
        return self.request("DELETE", url, query_params=query_params, headers=headers, body=body,
                            _request_timeout=_request_timeout)

    def POST(self, url, headers=None, query_params=None, post_params=None, body=None, _preload_content=True,
             _request_timeout=None):
        return self.request("POST", url, query_params=query_params, headers=headers, body=body,
                            _request_timeout=_request_timeout)

    def PUT(self, url, headers=None, query_params=None, post_params=None, body=None, _preload_content=True,
            _request_timeout=None):
        return self.request("PUT", url, query_params=query_params, headers=headers, body=body,
                            _request_timeout=_request_timeout)

    def PATCH(self, url, headers=None, query_params=None, post_params=None, body=None, _preload_content=True,
              _request_timeout=None):
        return self.request("PATCH", url, query_params=query_params, headers=headers, body=body,
                            _request_timeout=_request_timeout)


def _timeout_seconds(request_timeout):
    if request_timeout is None:
        return None
    if isinstance(request_timeout, tuple | list):
        return request_timeout[-1]
    return request_timeout


@contextmanager
def agent_api_client(infrastructure, mode):
    _enforce_mock_real_gate(infrastructure, mode)
    install_redaction_filter()
    configuration = kubernetes_client.Configuration()
    configuration.host = RELAY_HOST
    configuration.verify_ssl = True
    api_client = kubernetes_client.ApiClient(configuration)
    api_client.rest_client = AgentRelayRestClient(infrastructure.id)
    try:
        yield api_client
    finally:
        api_client.close()
