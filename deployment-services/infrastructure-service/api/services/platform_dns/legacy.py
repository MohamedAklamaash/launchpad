from django.conf import settings


def platform_dns_enabled() -> bool:
    """The platform-owned zone is a legacy path (LEGACY_PLATFORM_DNS_ENABLED, off by default).

    Off, nothing is written to it, nothing waits on the dns-writer, and its ledger
    (PlatformDnsRecord) blocks no delete: there is no writer left to drain it.
    """
    return bool(getattr(settings, "LEGACY_PLATFORM_DNS_ENABLED", False))
