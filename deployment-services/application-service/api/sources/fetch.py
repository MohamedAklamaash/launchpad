from api.sources.registry import provider_for_application


def resolve_commit_sha(application, ref: str | None = None) -> str:
    return provider_for_application(application).resolve_commit_sha(application, ref)


def fetch_source_tarball(application, sha: str, dest_path) -> str:
    return provider_for_application(application).fetch_source_tarball(application, sha, dest_path)
