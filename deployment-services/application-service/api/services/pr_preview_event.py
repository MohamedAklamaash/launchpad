import re
from dataclasses import dataclass

from aws.github_source import SourceFetchError

BUILD_ACTIONS = frozenset({"opened", "reopened", "synchronize"})
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9._/\-]{1,200}$")
MAX_TITLE_LENGTH = 255


@dataclass(frozen=True)
class PullRequestEvent:
    action: str
    number: int
    title: str
    head_ref: str
    head_sha: str
    base_ref: str
    head_repo: str | None
    head_repo_id: int | str | None
    base_repo: str | None
    base_repo_id: int | str | None
    merged: bool

    @property
    def builds(self) -> bool:
        return self.action in BUILD_ACTIONS

    @property
    def is_closing(self) -> bool:
        return self.action == "closed"

    @property
    def from_fork(self) -> bool:
        if not self.head_repo or not self.base_repo:
            return True
        if self.head_repo.lower() != self.base_repo.lower():
            return True
        return None not in (self.head_repo_id, self.base_repo_id) and self.head_repo_id != self.base_repo_id


def parse_pull_request_event(payload) -> PullRequestEvent | None:
    if not isinstance(payload, dict):
        return None
    pr = payload.get("pull_request")
    if not isinstance(pr, dict):
        return None
    number = payload.get("number", pr.get("number"))
    head, base = _section(pr, "head"), _section(pr, "base")
    if not isinstance(number, int) or isinstance(number, bool) or number <= 0:
        return None
    return PullRequestEvent(
        action=str(payload.get("action") or ""),
        number=number,
        title=str(pr.get("title") or "")[:MAX_TITLE_LENGTH],
        head_ref=str(head.get("ref") or ""),
        head_sha=str(head.get("sha") or ""),
        base_ref=str(base.get("ref") or ""),
        head_repo=_repo_name(head),
        head_repo_id=_repo_id(head),
        base_repo=_repo_name(base),
        base_repo_id=_repo_id(base),
        merged=pr.get("merged") is True,
    )


def has_buildable_head(event: PullRequestEvent) -> bool:
    ref = event.head_ref
    plain_ref = ".." not in ref and "//" not in ref and not ref.startswith(("/", ".", "-")) and not ref.endswith(("/", "."))
    return bool(_SHA_RE.match(event.head_sha) and _BRANCH_RE.match(ref) and plain_ref)


def targets_connected_repo(event: PullRequestEvent, app) -> bool:
    from api.sources.registry import provider_for_application

    try:
        repo = provider_for_application(app).parse_repo(app.project_remote_url)
    except SourceFetchError:
        return False
    return (event.base_repo or "").lower() == repo.path.lower()


def _section(pr: dict, key: str) -> dict:
    value = pr.get(key)
    return value if isinstance(value, dict) else {}


def _repo(section: dict) -> dict:
    value = section.get("repo")
    return value if isinstance(value, dict) else {}


def _repo_name(section: dict) -> str | None:
    name = _repo(section).get("full_name")
    return name if isinstance(name, str) and name else None


def _repo_id(section: dict) -> int | None:
    value = _repo(section).get("id")
    return value if isinstance(value, int) and not isinstance(value, bool) else None
