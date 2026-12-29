"""Source-provider ports: every catalog provider has exactly one implementation, and nothing outside
api/sources/ branches on which provider an application uses (builders, previews, webhooks and the
create path all go through the registry). GitHub-only modules that predate the port are listed."""
import re
from pathlib import Path

import pytest
from shared.source_catalog import SOURCE_PROVIDERS

from api.sources.port import SourceProvider
from api.sources.registry import PROVIDERS, missing_providers, provider_for_application

SERVICE = Path(__file__).resolve().parents[2]

PROVIDER_BRANCH = re.compile(
    r"source_provider\s*(==|!=|in\b)\s*[\['\"(]"
    r"|\.id\s*(==|!=)\s*['\"](github|gitlab|bitbucket)['\"]"
    r"|['\"](gitlab|bitbucket)['\"]"
)
BYPASS_IMPORT = re.compile(
    r"from aws\.github_source import\s*(\([^)]*\)|[^\n(]*)", re.DOTALL,
)
SOURCE_ENTRY_POINTS = ("fetch_source_tarball", "resolve_commit_sha")

# Modules that are the GitHub implementation or serve a GitHub-only route; nothing else may grow a
# provider branch. Lower a count when a branch moves behind the port.
PROVIDER_BRANCH_ALLOWED: dict[str, int] = {}
GITHUB_ONLY_MODULES = {"aws/github_source.py", "api/services/github_repos.py", "api/views/github_repos.py"}


def _python_files():
    for root in ("api", "aws", "core"):
        for path in (SERVICE / root).rglob("*.py"):
            rel = path.relative_to(SERVICE).as_posix()
            if rel.startswith(("api/tests/", "api/sources/", "api/migrations/")):
                continue
            yield rel, path.read_text()


def test_every_catalog_provider_has_one_implementation():
    assert missing_providers() == set()
    assert set(PROVIDERS) == set(SOURCE_PROVIDERS)
    assert all(isinstance(p, SourceProvider) and p.id == pid for pid, p in PROVIDERS.items())


def test_no_provider_branches_outside_the_source_package():
    grown = {}
    for rel, text in _python_files():
        hits = len(PROVIDER_BRANCH.findall(text))
        if hits > PROVIDER_BRANCH_ALLOWED.get(rel, 0):
            grown[rel] = hits
    assert not grown, (
        f"provider branching outside api/sources/: {grown}. Put the decision behind the provider in "
        "api/sources/ (and its display data in shared/source_catalog.py) instead."
    )


def test_builders_and_the_deploy_path_get_source_through_the_registry():
    bypass = []
    for rel, text in _python_files():
        if rel in GITHUB_ONLY_MODULES:
            continue
        for match in BYPASS_IMPORT.finditer(text):
            if any(name in match.group(1) for name in SOURCE_ENTRY_POINTS):
                bypass.append(rel)
    assert not bypass, f"import fetch_source_tarball/resolve_commit_sha from api.sources.fetch, not aws.github_source: {bypass}"


def test_an_application_with_an_unknown_provider_fails_with_a_clear_error():
    from api.sources.port import SourceFetchError

    with pytest.raises(SourceFetchError, match="not supported"):
        provider_for_application(type("App", (), {"source_provider": "sourcehut"})())
