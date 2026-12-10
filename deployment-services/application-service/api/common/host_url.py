import re

from django.conf import settings

DNS_LABEL_RE = re.compile(r"^[0-9a-f]{16}$")


def is_valid_dns_label(label: str | None) -> bool:
    return bool(label) and bool(DNS_LABEL_RE.fullmatch(label))

_SLUG_LABEL_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")

_HOSTNAME_RE = re.compile(
    r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$"
)


class HostUrlNotAvailable(ValueError):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def platform_base_domain() -> str | None:
    return getattr(settings, "PLATFORM_BASE_DOMAIN", None) or None


def _slug_for_host_mode(app_slug: str) -> str | None:
    if _SLUG_LABEL_RE.fullmatch(app_slug):
        return app_slug
    return None


def build_app_hostname(dns_label: str | None, app_slug: str) -> str:
    base_domain = platform_base_domain()
    if not base_domain:
        raise HostUrlNotAvailable("platform_domain_unconfigured")
    if not is_valid_dns_label(dns_label):
        raise HostUrlNotAvailable("dns_label_not_minted")
    safe_slug = _slug_for_host_mode(app_slug)
    if safe_slug is None:
        raise HostUrlNotAvailable("slug_not_hostname_safe")
    hostname = f"{safe_slug}.{dns_label}.{base_domain}"
    if not _HOSTNAME_RE.fullmatch(hostname):
        raise HostUrlNotAvailable("slug_not_hostname_safe")
    return hostname


def app_host_url(application) -> tuple[str | None, str | None]:
    from shared.enums.orchestrator import ComputeType

    if application.status != 'ACTIVE':
        return None, f"application_not_active_{application.status.lower()}"

    infra = application.infrastructure
    ready, reason = infra_host_ready(infra)
    if not ready:
        return None, reason

    is_eks = infra.compute_type == ComputeType.EKS
    route_applied = application.host_route_applied if is_eks else bool(application.host_forward_rule_arn)
    if not route_applied:
        return None, "host_route_not_applied"

    try:
        hostname = build_app_hostname(infra.dns_label, _app_slug(application.name))
    except HostUrlNotAvailable as exc:
        return None, exc.reason

    return f"https://{hostname}", None


def _app_slug(name: str) -> str:
    from api.common.naming import app_slug
    return app_slug(name)


def infra_host_ready(infrastructure) -> tuple[bool, str | None]:
    if not platform_base_domain():
        return False, "platform_domain_unconfigured"
    if not infrastructure.dns_label:
        return False, "dns_label_not_minted"
    if infrastructure.tls_status != "ISSUED":
        return False, "tls_not_issued"
    if not infrastructure.dns_synced:
        return False, "dns_not_synced"
    if not infrastructure.https_ready:
        return False, "https_listener_not_applied"
    return True, None
