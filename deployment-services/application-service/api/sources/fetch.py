"""What the builders and the deploy path call to get an application's source: the commit a ref
points at, and an archive of it. Routed to the application's provider."""
from api.sources.registry import provider_for_application


def resolve_commit_sha(application, ref: str | None = None) -> str:
    return provider_for_application(application).resolve_commit_sha(application, ref)


def fetch_source_tarball(application, sha: str, dest_path) -> str:
    return provider_for_application(application).fetch_source_tarball(application, sha, dest_path)
