"""The user's GitHub repositories and what a repository looks like before the first deploy.

Backs the repository picker in the new-application wizard: a short list of the repositories the
signed-in user can push to, and for one repository the default branch, where its Dockerfiles are
and which port the chosen one exposes. Read-only, through the same resilient client and token
seam as the build's source fetch (aws/github_source.py), so tests stub one thing.
"""

import base64
import logging
import re

import requests
from aws import github_source
from shared.mode import is_dev_mode

from api.builds.preflight import preflight_summary
from api.common.envs.application import app_config
from api.sources.env_example import MOCK_ENV_KEYS, env_example_keys
from api.sources.port import SourceLookupError

logger = logging.getLogger(__name__)

MAX_REPOS = 100
MAX_DOCKERFILE_DEPTH = 2
_EXPOSE_RE = re.compile(r"^\s*EXPOSE\s+(\d{2,5})", re.IGNORECASE | re.MULTILINE)
_DOCKERFILE_NAME_RE = re.compile(r"^(Dockerfile(\.[\w.-]+)?|[\w.-]+\.Dockerfile)$")


class GithubLookupError(SourceLookupError):
    """A GitHub call failed in a way the caller should show, with a stable code."""


def _timeout() -> float:
    return github_source._github_api_timeout()


def _get(token: str, path: str, params: dict | None = None) -> requests.Response:
    try:
        response = github_source._github_client().get(
            path, headers=github_source._auth_headers(token), params=params, timeout=_timeout(),
        )
    except requests.RequestException as e:
        raise GithubLookupError("github_unreachable", f"Could not reach GitHub: {type(e).__name__}") from e
    if response.status_code == 401:
        raise GithubLookupError("github_token_invalid", "GitHub no longer accepts the stored token. Connect GitHub again in Settings.", 409)
    if response.status_code == 403 and "rate limit" in (response.text or "").lower():
        raise GithubLookupError("github_rate_limited", "GitHub is rate limiting this account. Try again in a minute.", 429)
    return response


def _repo_summary(r: dict) -> dict:
    return {
        "full_name": r.get("full_name"),
        "html_url": r.get("html_url"),
        "default_branch": r.get("default_branch") or "main",
        "private": bool(r.get("private")),
        "description": (r.get("description") or "")[:140],
        "pushed_at": r.get("pushed_at"),
    }


def _mock_repositories(user) -> list[dict]:
    login = "you"
    github = (getattr(user, "metadata", None) or {}).get("github") if isinstance(getattr(user, "metadata", None), dict) else None
    if isinstance(github, dict) and github.get("username"):
        login = str(github["username"])
    names = [
        ("hello-launchpad", "Sample app: one Dockerfile, port 8080, answers 200 on /", "2026-12-10T09:00:00Z"),
        ("storefront", "Next.js storefront", "2026-12-09T15:12:00Z"),
        ("orders-api", "FastAPI service with a Dockerfile under services/api", "2026-12-01T11:30:00Z"),
    ]
    return [
        {"full_name": f"{login}/{n}", "html_url": f"https://github.com/{login}/{n}", "default_branch": "main",
         "private": n != "hello-launchpad", "description": d, "pushed_at": p}
        for n, d, p in names
    ]


def list_repositories(user, token: str | None, query: str = "") -> list[dict]:
    """Up to MAX_REPOS repositories the user can push to, most recently pushed first, filtered by name."""
    q = (query or "").strip().lower()
    if is_dev_mode(app_config.mode):
        repos = _mock_repositories(user)
    else:
        if not token:
            raise GithubLookupError("github_not_connected", "No GitHub token is stored for this account. Connect GitHub in Settings to list repositories.", 409)
        response = _get(token, "/user/repos", {"sort": "pushed", "per_page": MAX_REPOS, "affiliation": "owner,collaborator,organization_member"})
        if response.status_code != 200:
            raise GithubLookupError("github_error", f"GitHub API returned status {response.status_code} listing repositories")
        repos = [_repo_summary(r) for r in response.json() if isinstance(r, dict)]
    if q:
        repos = [r for r in repos if q in (r["full_name"] or "").lower() or q in (r["description"] or "").lower()]
    return repos


def _dockerfile_candidates(paths: list[str]) -> list[str]:
    found = []
    for p in paths:
        parts = p.split("/")
        if len(parts) > MAX_DOCKERFILE_DEPTH + 1:
            continue
        if _DOCKERFILE_NAME_RE.match(parts[-1]):
            found.append(p)
    # Root first, then shortest path, then alphabetical; a plain "Dockerfile" beats variants.
    return sorted(found, key=lambda p: (p.count("/"), 0 if p.rsplit("/", 1)[-1] == "Dockerfile" else 1, p))


def parse_exposed_port(dockerfile: str) -> int | None:
    m = _EXPOSE_RE.search(dockerfile or "")
    if not m:
        return None
    port = int(m.group(1))
    return port if 1 <= port <= 65535 else None


def _mock_inspection(owner: str, repo: str, branch: str | None) -> dict:
    layouts = {
        "orders-api": (["services/api/Dockerfile"], "services/api/Dockerfile", 8000),
        "storefront": (["Dockerfile"], "Dockerfile", 3000),
    }
    dockerfiles, chosen, port = layouts.get(repo, (["Dockerfile"], "Dockerfile", 8080))
    return {
        "full_name": f"{owner}/{repo}",
        "default_branch": "main",
        "branch": branch or "main",
        "dockerfiles": dockerfiles,
        "dockerfile_path": chosen,
        "port": port,
        "suggested_name": repo,
        "env_keys": MOCK_ENV_KEYS.get(repo, []),
    }


def inspect_repository(token: str | None, remote_url: str, branch: str | None = None) -> dict:
    """Default branch, Dockerfile locations (root and one level down) and the chosen one's EXPOSE port."""
    owner, repo = github_source.parse_owner_repo(remote_url)
    if is_dev_mode(app_config.mode):
        return _mock_inspection(owner, repo, branch)
    if not token:
        raise GithubLookupError("github_not_connected", "No GitHub token is stored for this account. Connect GitHub in Settings to inspect repositories.", 409)

    meta = _get(token, f"/repos/{owner}/{repo}")
    if meta.status_code == 404:
        raise GithubLookupError("repo_not_found", "GitHub returned 404 for this repository. Check the URL, and that the signed-in GitHub account can read it.", 404)
    if meta.status_code != 200:
        raise GithubLookupError("github_error", f"GitHub API returned status {meta.status_code} reading the repository")
    default_branch = meta.json().get("default_branch") or "main"
    ref = (branch or "").strip() or default_branch

    tree = _get(token, f"/repos/{owner}/{repo}/git/trees/{ref}", {"recursive": "1"})
    if tree.status_code == 404:
        raise GithubLookupError("branch_not_found", f"Branch {ref} does not exist in this repository.", 404)
    if tree.status_code != 200:
        raise GithubLookupError("github_error", f"GitHub API returned status {tree.status_code} reading the branch")
    entries = tree.json().get("tree") or []
    paths = [e.get("path", "") for e in entries if isinstance(e, dict) and e.get("type") == "blob"]
    dockerfiles = _dockerfile_candidates(paths)

    def read_file(path: str) -> str | None:
        content = _get(token, f"/repos/{owner}/{repo}/contents/{path}", {"ref": ref})
        if content.status_code != 200:
            return None
        body = content.json()
        raw = body.get("content") if isinstance(body, dict) else None
        if not isinstance(raw, str):
            return None
        try:
            return base64.b64decode(raw).decode("utf-8", errors="replace")
        except ValueError:
            return None

    chosen = dockerfiles[0] if dockerfiles else None
    port = parse_exposed_port(read_file(chosen) or "") if chosen else None

    return {
        "full_name": f"{owner}/{repo}",
        "default_branch": default_branch,
        "branch": ref,
        "dockerfiles": dockerfiles,
        "dockerfile_path": chosen,
        "port": port,
        "suggested_name": re.sub(r"[^a-z0-9-]+", "-", repo.lower()).strip("-")[:63] or None,
        "preflight": preflight_summary(paths, dockerfiles, read_file),
        "env_keys": env_example_keys(paths, read_file),
    }
