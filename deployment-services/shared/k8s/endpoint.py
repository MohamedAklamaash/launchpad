"""Which customer-supplied Kubernetes API server addresses Launchpad may dial, and how.

A bring-your-own cluster's API server URL comes from the customer, so it is an SSRF vector into
the platform's own network. Every dial goes through pin(): https only, every resolved address
must be public, and the connection is made to the vetted IP with TLS verified against the
original hostname (tls_server_name), so a later DNS change cannot re-point a vetted name.

Cloud metadata, link-local, multicast and unspecified addresses are refused always. Loopback
and private ranges are refused unless LAUNCHPAD_K8S_ALLOW_PRIVATE_ENDPOINTS=true, a test-only
switch (the kind lane's API server is 127.0.0.1) that is refused in production.
"""
import ipaddress
import os
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

from shared.mode import is_production_deploy

ALLOW_PRIVATE_ENV = "LAUNCHPAD_K8S_ALLOW_PRIVATE_ENDPOINTS"
MAX_URL_LENGTH = 512

_ALWAYS_BLOCKED = tuple(ipaddress.ip_network(n) for n in (
    "0.0.0.0/8",
    "169.254.0.0/16",
    "100.100.100.200/32",
    "192.0.0.0/24",
    "224.0.0.0/4",
    "240.0.0.0/4",
    "::/128",
    "fe80::/10",
    "fd00:ec2::254/128",
    "ff00::/8",
    "::/96",
    "64:ff9b::/96",
    "64:ff9b:1::/48",
    "2001::/32",
))
_PRIVATE = tuple(ipaddress.ip_network(n) for n in (
    "10.0.0.0/8",
    "100.64.0.0/10",
    "127.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "198.18.0.0/15",
    "::1/128",
    "fc00::/7",
))


class UnsafeEndpoint(ValueError):
    pass


@dataclass(frozen=True)
class PinnedEndpoint:
    url: str
    tls_server_name: str | None
    host: str
    port: int


def allow_private_endpoints() -> bool:
    if os.environ.get(ALLOW_PRIVATE_ENV, "").strip().lower() != "true":
        return False
    if is_production_deploy():
        raise UnsafeEndpoint(f"{ALLOW_PRIVATE_ENV} is a test-only switch and is refused in production.")
    return True


def parse_server(server) -> tuple[str, int]:
    if not isinstance(server, str) or not server or len(server) > MAX_URL_LENGTH:
        raise UnsafeEndpoint("server must be an https:// URL")
    try:
        parts = urlsplit(server.strip())
        port = parts.port or 443
    except ValueError:
        raise UnsafeEndpoint("server is not a valid URL") from None
    if parts.scheme != "https":
        raise UnsafeEndpoint("server must use https://")
    if parts.username is not None or parts.password is not None:
        raise UnsafeEndpoint("server must not carry credentials")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise UnsafeEndpoint("server must be scheme://host[:port] with no path, query or fragment")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host or len(host) > 253:
        raise UnsafeEndpoint("server has no host")
    return host, port


def _canonical(ip):
    if ip.version == 6 and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip.version == 6 and ip.sixtofour is not None:
        return ip.sixtofour
    return ip


def check_address(address, *, allow_private: bool) -> None:
    try:
        ip = _canonical(ipaddress.ip_address(str(address).split("%", 1)[0]))
    except ValueError:
        raise UnsafeEndpoint("server resolved to an invalid address") from None
    if any(ip in net for net in _ALWAYS_BLOCKED if net.version == ip.version):
        raise UnsafeEndpoint("server resolves to a link-local, metadata or reserved address")
    if not allow_private and any(ip in net for net in _PRIVATE if net.version == ip.version):
        raise UnsafeEndpoint("server resolves to a private or loopback address Launchpad cannot reach")


def _literal(host):
    try:
        return ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return None


def resolve(host: str, port: int, *, allow_private: bool, resolver=None) -> list[str]:
    literal = _literal(host)
    if literal is not None:
        check_address(literal, allow_private=allow_private)
        return [str(literal)]
    try:
        infos = (resolver or socket.getaddrinfo)(host, port, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError, OSError):
        raise UnsafeEndpoint("server host does not resolve") from None
    addresses = list(dict.fromkeys(info[4][0] for info in infos))
    if not addresses:
        raise UnsafeEndpoint("server host does not resolve")
    for address in addresses:
        check_address(address, allow_private=allow_private)
    return addresses


def pin(server, *, resolver=None) -> PinnedEndpoint:
    host, port = parse_server(server)
    address = resolve(host, port, allow_private=allow_private_endpoints(), resolver=resolver)[0]
    shown = f"[{address}]" if ":" in address else address
    return PinnedEndpoint(
        url=f"https://{shown}:{port}",
        tls_server_name=None if _literal(host) is not None else host,
        host=host,
        port=port,
    )
