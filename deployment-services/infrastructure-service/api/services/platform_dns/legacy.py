from django.conf import settings


def platform_dns_enabled() -> bool:
    return bool(getattr(settings, "LEGACY_PLATFORM_DNS_ENABLED", False))
