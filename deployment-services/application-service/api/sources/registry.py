"""Which source provider an application uses, chosen from data: its `source_provider`. One
implementation per id in shared/source_catalog.py; no caller names a provider
(`api/tests/test_source_provider_ports.py` fails on new branches outside this package)."""
from django.conf import settings
from shared.source_catalog import SOURCE_PROVIDERS, enabled_source_provider_ids

from api.sources.bitbucket import BitbucketSource
from api.sources.github import GitHubSource
from api.sources.gitlab import GitLabSource
from api.sources.port import SourceFetchError, SourceProvider

PROVIDERS: dict[str, SourceProvider] = {p.id: p for p in (GitHubSource(), GitLabSource(), BitbucketSource())}


def missing_providers() -> set[str]:
    return set(SOURCE_PROVIDERS) - set(PROVIDERS)


def enabled_ids() -> tuple[str, ...]:
    return enabled_source_provider_ids(bool(getattr(settings, "SOURCE_PROVIDERS_ENABLED", False)))


def provider_by_id(provider_id: str) -> SourceProvider | None:
    return PROVIDERS.get(provider_id)


def enabled_provider(provider_id: str) -> SourceProvider | None:
    return PROVIDERS.get(provider_id) if provider_id in enabled_ids() else None


def provider_for_application(application) -> SourceProvider:
    """The application's provider. A provider switched off after the application was made still
    resolves, so existing deploys and webhooks keep working until the owner removes the application."""
    provider = PROVIDERS.get(getattr(application, "source_provider", None) or "github")
    if provider is None:
        raise SourceFetchError("This application's source provider is not supported")
    return provider
