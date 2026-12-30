"""HTTP for source providers whose host a user can choose (self-managed GitLab) or that redirect
downloads elsewhere (Bitbucket archives).

The rules: https only, no credentials in the URL, every address the host resolves to must be public
(no loopback, private, link-local, metadata, shared or reserved ranges), the address actually connected
to is checked again (a DNS answer can change between lookup and connect), redirects are followed by hand
so each hop is checked, and the Authorization header never follows a redirect to another host.
Responses are size-capped and every call has a timeout.
"""
import ipaddress
import logging
import os
import socket
from urllib.parse import urljoin, urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

logger = logging.getLogger(__name__)

MAX_REDIRECTS = 3
DEFAULT_JSON_MAX_BYTES = 8 * 1024 * 1024
TEST_HOSTS_ENV = "CLOUD_API_ENDPOINT_URL_SOURCE_TEST_HOSTS"


class UnsafeUrlError(Exception):
    """The URL points somewhere Launchpad will not fetch from; the message is safe to show."""


def _allow_test_hosts() -> bool:
    return os.environ.get(TEST_HOSTS_ENV, "").strip() == "1"


def allowed_schemes() -> tuple[str, ...]:
    return ("https", "http") if _allow_test_hosts() else ("https",)


def is_public_address(raw: str) -> bool:
    try:
        ip = ipaddress.ip_address(raw.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def _resolve(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise UnsafeUrlError(f"Could not resolve the host {host}") from None
    return sorted({info[4][0] for info in infos})


def check_url(url: str) -> str:
    """Raises UnsafeUrlError unless the URL may be fetched. Returns the URL unchanged."""
    parts = urlsplit(url)
    test_hosts = _allow_test_hosts()
    if parts.scheme != "https" and not (test_hosts and parts.scheme == "http"):
        raise UnsafeUrlError("Only https URLs are allowed")
    if parts.username or parts.password:
        raise UnsafeUrlError("The URL must not contain credentials")
    host = parts.hostname
    if not host:
        raise UnsafeUrlError("The URL has no host")
    if test_hosts:
        return url
    try:
        port = parts.port or 443
    except ValueError:
        raise UnsafeUrlError("The URL has an invalid port") from None
    addresses = _resolve(host, port)
    if not addresses or not all(is_public_address(a) for a in addresses):
        raise UnsafeUrlError(f"{host} resolves to a private or reserved address, which Launchpad will not contact")
    return url


class _GuardMixin:
    def _new_conn(self):
        sock = super()._new_conn()
        if _allow_test_hosts():
            return sock
        peer = sock.getpeername()[0]
        if not is_public_address(peer):
            sock.close()
            raise UnsafeUrlError("The connection went to a private or reserved address")
        return sock


class _GuardedHTTPConnection(_GuardMixin, HTTPConnection):
    pass


class _GuardedHTTPSConnection(_GuardMixin, HTTPSConnection):
    pass


class _GuardedHTTPPool(HTTPConnectionPool):
    ConnectionCls = _GuardedHTTPConnection


class _GuardedHTTPSPool(HTTPSConnectionPool):
    ConnectionCls = _GuardedHTTPSConnection


class _GuardedAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {"http": _GuardedHTTPPool, "https": _GuardedHTTPSPool}


def _session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False
    adapter = _GuardedAdapter()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def request(method: str, url: str, *, headers=None, params=None, json=None, stream=False,
            timeout=(10, 30), data=None) -> requests.Response:
    """One request with every redirect hop checked. Raises UnsafeUrlError or requests.RequestException."""
    session = _session()
    headers = dict(headers or {})
    current = check_url(url)
    for _ in range(MAX_REDIRECTS + 1):
        try:
            response = session.request(
                method, current, headers=headers, params=params, json=json, data=data, stream=stream,
                timeout=timeout, allow_redirects=False,
            )
        except requests.exceptions.ConnectionError as e:
            unsafe = _unsafe_cause(e)
            if unsafe is not None:
                raise unsafe from None
            raise
        if response.status_code not in (301, 302, 303, 307, 308):
            return response
        target = response.headers.get("Location")
        response.close()
        if not target:
            raise UnsafeUrlError("The server redirected without saying where")
        nxt = check_url(urljoin(current, target))
        if urlsplit(nxt).netloc != urlsplit(current).netloc:
            headers.pop("Authorization", None)
            headers.pop("PRIVATE-TOKEN", None)
        current, params = nxt, None
        if response.status_code == 303:
            method, json, data = "GET", None, None
    raise UnsafeUrlError("Too many redirects")


def _unsafe_cause(error: BaseException):
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if isinstance(error, UnsafeUrlError):
            return error
        error = error.__cause__ or error.__context__ or (error.args[0] if error.args and isinstance(error.args[0], BaseException) else None)
    return None


def read_capped(response: requests.Response, max_bytes: int) -> bytes:
    chunks, total = [], 0
    try:
        for chunk in response.iter_content(chunk_size=64 * 1024):
            total += len(chunk)
            if total > max_bytes:
                raise UnsafeUrlError("The response was larger than Launchpad accepts")
            chunks.append(chunk)
    finally:
        response.close()
    return b"".join(chunks)
