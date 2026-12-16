"""One way to reach a bring-your-own Kubernetes API server, whatever the reachability mode.

`transport_for(infra)` returns a ClusterTransport: raw Kubernetes REST (method, path, query, JSON
body) in, (HTTP status, JSON body) out. 4xx answers come back as a status, never as an exception;
only "could not reach or trust the cluster" failures raise ProvisioningUnavailable with the fixed
messages in provisioning_messages (no token, CA or upstream body ever reaches a log or a response).

- DirectTransport: Launchpad dials the API server. The address is pinned to a vetted public IP
  (shared.k8s.endpoint), TLS is verified against the CA the onboarding script reported with the
  original host name, redirects are never followed, and every call has connect/read timeouts.
- AgentTransport (connect_mode "agent"): nothing dials in; the in-cluster agent long-polls
  Launchpad and runs signed commands (api/cloud_providers/byo/agent.py).

The connection probe, discovery (byo/discovery.py), teardown (byo/ops.py) and the relay that
application-service's deploy path uses are all built on this port, so a new mode is one class.
"""
import contextlib
import json

from api.cloud_providers.byo import cluster

CONNECT_MODES = ("direct", "agent")
DEFAULT_CONNECT_MODE = "direct"
JSON_HEADERS = {"Accept": "application/json", "Content-Type": "application/json"}


def connect_mode(infra) -> str:
    identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
    return str(identity.get("connect_mode") or DEFAULT_CONNECT_MODE)


class ClusterTransport:
    """Usable as a context manager to keep one connection across several requests; a bare
    request() opens and closes what it needs."""

    def request(self, method: str, path: str, params: dict | None = None, body: dict | None = None) -> tuple[int, dict]:
        raise NotImplementedError

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class DirectTransport(ClusterTransport):
    def __init__(self, infra):
        self.infra = infra
        self._stack = None
        self._api = None
        self._reached = None

    def _open(self):
        from api.common.envs.application import app_config
        from shared.k8s.client import k8s_api_client

        stack = contextlib.ExitStack()
        reached = cluster.access(self.infra)
        api = stack.enter_context(k8s_api_client(
            self.infra, app_config.mode, endpoint=reached["endpoint"], ca_data=reached["ca_data"],
            token=reached["token"], tls_server_name=reached["tls_server_name"],
        ))
        return stack, api, reached

    def __enter__(self):
        self._stack, self._api, self._reached = self._open()
        return self

    def __exit__(self, *exc):
        stack, self._stack, self._api, self._reached = self._stack, None, None, None
        if stack is not None:
            stack.close()
        return False

    def request(self, method, path, params=None, body=None):
        from urllib3.exceptions import HTTPError

        if self._api is not None:
            return self._send(self._api, self._reached, method, path, params, body)
        try:
            stack, api, reached = self._open()
        except (HTTPError, OSError) as e:
            raise cluster.translate_error(e) from None
        with stack:
            return self._send(api, reached, method, path, params, body)

    def _send(self, api, reached, method, path, params, body):
        from kubernetes.client.rest import ApiException
        from urllib3.exceptions import HTTPError

        query = sorted((str(k), str(v)) for k, v in (params or {}).items())
        headers = {**JSON_HEADERS, "Authorization": f"Bearer {reached['token']}"}
        try:
            response = api.rest_client.request(
                method.upper(), reached["endpoint"] + path, query_params=query, headers=headers,
                body=body, _preload_content=True,
            )
        except ApiException as e:
            if e.status and 400 <= e.status < 600:
                return e.status, _json(e.body)
            raise cluster.translate_error(e) from None
        except (HTTPError, OSError) as e:
            raise cluster.translate_error(e) from None
        return response.status, _json(response.data)


def _json(data) -> dict:
    if data is None or data == b"" or data == "":
        return {}
    if isinstance(data, bytes | bytearray):
        data = data.decode("utf-8", "replace")
    try:
        parsed = json.loads(data)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {"items": parsed}


def transport_for(infra) -> ClusterTransport:
    mode = connect_mode(infra)
    if mode == "agent":
        from api.cloud_providers.byo.agent import AgentTransport

        return AgentTransport(infra)
    if mode != DEFAULT_CONNECT_MODE:
        raise ValueError(f"unknown Kubernetes connect mode {mode!r}")
    return DirectTransport(infra)
