from api.cloud_providers.adapters.aws import AwsAdapter
from api.cloud_providers.adapters.azure import AzureAdapter
from api.cloud_providers.adapters.byo import ByoKubernetesAdapter
from api.cloud_providers.adapters.gcp import GcpAdapter
from shared.cloud_catalog import PROVIDER_IDS, capabilities

ADAPTERS = {adapter.provider_id: adapter for adapter in (AwsAdapter(), GcpAdapter(), AzureAdapter(), ByoKubernetesAdapter())}


def adapter_for(provider_id):
    return ADAPTERS.get(str(provider_id or "").lower())


def provider_capabilities():
    from django.conf import settings

    return capabilities(
        background_jobs_enabled=bool(settings.BACKGROUND_JOBS_ENABLED),
        available=lambda provider_id: ADAPTERS[provider_id].available(),
        compute_enabled=lambda compute_type: next(
            a for a in ADAPTERS.values() if compute_type in a.catalog.compute_ids()
        ).compute_enabled(compute_type),
        databases_enabled=lambda compute_type: next(
            a for a in ADAPTERS.values() if compute_type in a.catalog.compute_ids()
        ).databases_enabled(compute_type),
        database_options=lambda provider_id, engine: ADAPTERS[provider_id].database_options(engine),
        default_trust_mode=lambda provider_id: ADAPTERS[provider_id].default_trust_mode(),
        discovers=lambda provider_id: ADAPTERS[provider_id].discovers(),
    )


def missing_adapters():
    return sorted(set(PROVIDER_IDS) - set(ADAPTERS))


def discovery_providers():
    return sorted(provider_id for provider_id, adapter in ADAPTERS.items() if adapter.discovers())
