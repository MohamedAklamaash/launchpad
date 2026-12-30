"""What a repository looks like before the first deploy, for the providers that list a file tree:
Dockerfile locations and the chosen one's EXPOSE port. The Dockerfile rules are GitHub's
(api/services/github_repos.py); the demo data is the same sample set under a provider's host."""
import re
from collections.abc import Callable

from api.builds.preflight import preflight_summary
from api.services.github_repos import (
    MAX_REPOS,
    _dockerfile_candidates,
    parse_exposed_port,
)
from api.sources.env_example import MOCK_ENV_KEYS, env_example_keys

__all__ = ["MAX_REPOS", "mock_inspection", "mock_repositories", "summarize"]

_MOCK_REPOS = (
    ("hello-launchpad", "Sample app: one Dockerfile, port 8080, answers 200 on /", "2026-12-10T09:00:00Z"),
    ("storefront", "Next.js storefront", "2026-12-09T15:12:00Z"),
    ("orders-api", "FastAPI service with a Dockerfile under services/api", "2026-12-01T11:30:00Z"),
)


def suggested_name(repo: str) -> str | None:
    return re.sub(r"[^a-z0-9-]+", "-", repo.lower()).strip("-")[:63] or None


def summarize(full_name: str, default_branch: str, ref: str, paths: list[str],
              read_file: Callable[[str], str | None]) -> dict:
    dockerfiles = _dockerfile_candidates(paths)
    chosen = dockerfiles[0] if dockerfiles else None
    port = parse_exposed_port(read_file(chosen) or "") if chosen else None
    return {
        "full_name": full_name,
        "default_branch": default_branch,
        "branch": ref,
        "dockerfiles": dockerfiles,
        "dockerfile_path": chosen,
        "port": port,
        "suggested_name": suggested_name(full_name.rsplit("/", 1)[-1]),
        "preflight": preflight_summary(paths, dockerfiles, read_file),
        "env_keys": env_example_keys(paths, read_file),
    }


def mock_repositories(web_base: str, login: str) -> list[dict]:
    return [
        {"full_name": f"{login}/{name}", "html_url": f"{web_base}/{login}/{name}", "default_branch": "main",
         "private": name != "hello-launchpad", "description": description, "pushed_at": pushed}
        for name, description, pushed in _MOCK_REPOS
    ]


def mock_inspection(full_name: str, branch: str | None) -> dict:
    repo = full_name.rsplit("/", 1)[-1]
    layouts = {
        "orders-api": (["services/api/Dockerfile"], "services/api/Dockerfile", 8000),
        "storefront": (["Dockerfile"], "Dockerfile", 3000),
    }
    dockerfiles, chosen, port = layouts.get(repo, (["Dockerfile"], "Dockerfile", 8080))
    return {
        "full_name": full_name, "default_branch": "main", "branch": branch or "main",
        "dockerfiles": dockerfiles, "dockerfile_path": chosen, "port": port, "suggested_name": suggested_name(repo),
        "env_keys": MOCK_ENV_KEYS.get(repo, []),
    }
