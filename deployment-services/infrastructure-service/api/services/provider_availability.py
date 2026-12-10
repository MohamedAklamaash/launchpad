from django.conf import settings
from shared.cloud_catalog import GA, get_provider
from shared.enums.orchestrator import ComputeType


def provider_available(provider_id) -> bool:
    provider = get_provider(provider_id)
    if provider is None:
        return False
    if provider.status == GA:
        return True
    return bool(getattr(settings, "DEMO_MODE", False))


def compute_enabled(compute_type) -> bool:
    if compute_type == ComputeType.EKS:
        return bool(settings.EKS_ENABLED)
    return True
