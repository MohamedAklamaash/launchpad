import ipaddress
import logging
import time

import dns.exception
import dns.flags
import dns.message
import dns.name
import dns.query
import dns.rdatatype
import dns.resolver

logger = logging.getLogger(__name__)

CHALLENGE_LABEL = "_launchpad-challenge"

_TOTAL_LOOKUP_DEADLINE_SECONDS = 10.0
_PER_CALL_TIMEOUT_SECONDS = 3.0

_MAX_LABELS_TO_WALK = 10
_MAX_NS_HOSTS = 4
_MAX_NS_IPS = 8


class AuthoritativeLookupError(RuntimeError):
    pass


class MockRealMismatch(RuntimeError):
    pass


class _Deadline:
    def __init__(self, total_seconds: float):
        self._deadline = time.monotonic() + total_seconds

    def remaining(self) -> float:
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise AuthoritativeLookupError("authoritative lookup exceeded its time budget")
        return left

    def per_call(self) -> float:
        return min(_PER_CALL_TIMEOUT_SECONDS, self.remaining())


_NAT64_WELL_KNOWN_PREFIX = ipaddress.ip_network("64:ff9b::/96")


def _embedded_ipv4(ip_obj: "ipaddress.IPv6Address") -> "ipaddress.IPv4Address | None":
    if not isinstance(ip_obj, ipaddress.IPv6Address):
        return None
    if ip_obj.ipv4_mapped is not None:
        return ip_obj.ipv4_mapped
    packed = ip_obj.packed
    if packed[:12] == b"\x00" * 12 and int(ip_obj) > 1:
        return ipaddress.IPv4Address(packed[12:])
    return None


def _is_global_ip(ip: str) -> bool:
    try:
        ip_obj = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj in _NAT64_WELL_KNOWN_PREFIX:
        return False
    embedded_ipv4 = _embedded_ipv4(ip_obj)
    if embedded_ipv4 is not None:
        ip_obj = embedded_ipv4
    return ip_obj.is_global


def _zone_nameservers(hostname: str, deadline: _Deadline) -> list[str]:
    labels = hostname.split(".")
    walked = 0
    last_exc = None
    for i in range(len(labels) - 1):
        if walked >= _MAX_LABELS_TO_WALK:
            break
        walked += 1
        zone = ".".join(labels[i:])
        try:
            answer = dns.resolver.resolve(zone, "NS", lifetime=deadline.per_call())
            return sorted({str(r.target).rstrip(".") for r in answer})[:_MAX_NS_HOSTS]
        except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
            continue
        except (dns.exception.DNSException, OSError) as exc:
            last_exc = exc
            continue
    raise AuthoritativeLookupError(
        f"no NS records found walking up from {hostname!r}" + (f" ({last_exc})" if last_exc else "")
    )


def _resolve_nameserver_ips(ns_hosts: list[str], deadline: _Deadline) -> list[str]:
    ips: list[str] = []
    for host in ns_hosts:
        for rtype in ("A", "AAAA"):
            if len(ips) >= _MAX_NS_IPS:
                return ips[:_MAX_NS_IPS]
            try:
                answer = dns.resolver.resolve(host, rtype, lifetime=deadline.per_call())
            except (dns.exception.DNSException, OSError):
                continue
            for r in answer:
                ip = str(r)
                if _is_global_ip(ip):
                    ips.append(ip)
                else:
                    logger.warning("dropping non-global authoritative-NS IP %r for %r", ip, host)
                if len(ips) >= _MAX_NS_IPS:
                    break
    return ips[:_MAX_NS_IPS]


def _extract_txt_values(response, query_name: dns.name.Name) -> list[str]:
    if not (response.flags & dns.flags.AA):
        return []
    try:
        canonical = response.canonical_name()
    except Exception:
        return []
    if canonical != query_name:
        return []

    values = []
    for rrset in response.answer:
        if rrset.rdtype != dns.rdatatype.TXT or rrset.name != query_name:
            continue
        for item in rrset:
            values.append(b"".join(item.strings).decode("utf-8", errors="replace"))
    return values


def _fetch_authoritative_txt_real(hostname: str, deadline: _Deadline) -> list[str]:
    query_name = dns.name.from_text(f"{CHALLENGE_LABEL}.{hostname}")
    ns_hosts = _zone_nameservers(hostname, deadline)
    ips = _resolve_nameserver_ips(ns_hosts, deadline)
    if not ips:
        raise AuthoritativeLookupError(f"could not resolve any authoritative nameserver IP for {hostname!r}")

    query = dns.message.make_query(query_name, dns.rdatatype.TXT)
    query.flags &= ~dns.flags.RD

    last_exc = None
    for ip in ips:
        try:
            response = dns.query.udp(query, ip, timeout=deadline.per_call())
        except (dns.exception.DNSException, OSError) as exc:
            last_exc = exc
            continue
        return _extract_txt_values(response, query_name)
    raise AuthoritativeLookupError(
        f"no authoritative nameserver answered for {query_name!r} ({last_exc})"
    )


def fetch_authoritative_txt_records(hostname: str, *, infra_is_mock: bool, dev_mode: bool) -> list[str]:
    if infra_is_mock and not dev_mode:
        raise MockRealMismatch("refusing authoritative DNS lookup for a mock infrastructure outside dev mode")
    if dev_mode and not infra_is_mock:
        raise MockRealMismatch("refusing a real authoritative DNS lookup against a mock infrastructure check inside dev mode")

    if dev_mode:
        return _shared_fake_resolver().get_txt(hostname)
    return _fetch_authoritative_txt_real(hostname, _Deadline(_TOTAL_LOOKUP_DEADLINE_SECONDS))


def verify_ownership_token(domain, *, infra_is_mock: bool, dev_mode: bool) -> bool:
    try:
        values = fetch_authoritative_txt_records(domain.hostname, infra_is_mock=infra_is_mock, dev_mode=dev_mode)
    except AuthoritativeLookupError:
        logger.warning("authoritative TXT lookup failed for %r", domain.hostname, exc_info=True)
        return False
    return any(domain.check_ownership_token(value) for value in values)


_fake_resolver_singleton = None


def _shared_fake_resolver():
    global _fake_resolver_singleton
    if _fake_resolver_singleton is None:
        _fake_resolver_singleton = FakeAuthoritativeResolver()
    return _fake_resolver_singleton


def reset_fake_resolver_for_tests() -> None:
    global _fake_resolver_singleton
    _fake_resolver_singleton = None


class FakeAuthoritativeResolver:
    def __init__(self):
        self._records: dict[str, list[str]] = {}

    def set_txt(self, hostname: str, value: str) -> None:
        self._records.setdefault(hostname, [])
        if value not in self._records[hostname]:
            self._records[hostname].append(value)

    def clear_txt(self, hostname: str) -> None:
        self._records.pop(hostname, None)

    def get_txt(self, hostname: str) -> list[str]:
        return list(self._records.get(hostname, []))
