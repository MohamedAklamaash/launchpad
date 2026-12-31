from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from aws.github_source import SourceFetchError

__all__ = [
    "ChangeAccess", "ChangeTarget", "InvalidWebhookPayload", "PullRequestLink", "PushRef", "RepoRef",
    "SourceFetchError", "SourceLookupError", "SourceProvider", "WebhookDelivery",
]


class SourceLookupError(Exception):

    def __init__(self, code: str, message: str, status: int = 502):
        super().__init__(message)
        self.code = code
        self.status = status


class InvalidWebhookPayload(Exception):
    pass


@dataclass(frozen=True)
class RepoRef:
    base_url: str
    path: str

    @property
    def full_name(self) -> str:
        return self.path


@dataclass(frozen=True)
class PushRef:
    ref: str
    sha: str
    deleted: bool = False


@dataclass(frozen=True)
class WebhookDelivery:
    kind: str
    event: str = ""
    pushes: tuple[PushRef, ...] = ()
    pull_request: object | None = None
    extra: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ChangeTarget:
    user: object
    repo: RepoRef
    branch: str = ""


@dataclass(frozen=True)
class ChangeAccess:
    can_write: bool
    identity: str = ""
    reason: str = ""
    message: str = ""
    reconnect: str = ""


@dataclass(frozen=True)
class PullRequestLink:
    number: int
    url: str
    created: bool = True


class SourceProvider(ABC):
    id: str
    label: str
    url_hint: str
    comments_on_pull_requests = False
    can_propose_changes = False
    can_set_file_mode = False
    change_request_noun = "pull request"

    @abstractmethod
    def owns_url(self, url: str) -> bool:
        pass

    @abstractmethod
    def parse_repo(self, remote_url: str) -> RepoRef:
        pass

    @abstractmethod
    def pull_request_url(self, repo: RepoRef, number: int) -> str: ...

    def normalize_connection(self, base_url: str | None, token: str, username: str | None) -> tuple[str, str]:
        raise SourceLookupError(
            "connect_with_oauth", f"{self.label} is connected by signing in, not with a pasted token.", 400,
        )

    def connections(self, user) -> list[dict]:
        from api.sources import credentials

        return [
            {"provider": self.id, "base_url": c.base_url, "account_label": c.account_label,
             "created_at": c.created_at.isoformat(), "status": c.status, "auth": c.token_kind}
            for c in credentials.for_provider(user, self.id)
        ]

    def dependent_applications(self, user, base_url: str | None) -> list[dict]:
        from urllib.parse import urlparse

        from api.models.application import Application

        host = urlparse(base_url or "").netloc.lower()
        apps = Application.objects.filter(user=user, source_provider=self.id).order_by("name")
        return [
            {"id": str(a.id), "name": a.name, "auto_deploy": bool(a.github_webhook_secret) and not a.auto_deploy_paused}
            for a in apps
            if not host or urlparse(a.project_remote_url).netloc.lower() == host
        ]

    def listing_hosts(self, user) -> list[str | None]:
        return [c["base_url"] for c in self.connections(user)]

    @abstractmethod
    def validate_connection(self, secret: str, base_url: str) -> str:
        pass

    @abstractmethod
    def list_repositories(self, user, query: str, base_url: str | None = None) -> list[dict]: ...

    @abstractmethod
    def inspect_repository(self, user, remote_url: str, branch: str | None) -> dict: ...

    @abstractmethod
    def resolve_commit_sha(self, application, ref: str | None) -> str: ...

    @abstractmethod
    def fetch_source_tarball(self, application, sha: str, dest_path) -> str: ...

    @abstractmethod
    def verify_signature(self, headers, body: bytes, secret: str) -> bool: ...

    @abstractmethod
    def parse_delivery(self, headers, data, body: bytes) -> WebhookDelivery:
        pass

    def complete_pull_request(self, application, event):
        return event

    def comment_on_pull_request(self, application, number: int, body: str) -> int | None:
        return None

    def register_webhook(self, application, url: str, secret: str) -> str | None:
        return None

    def delete_webhook(self, application, hook_id: str) -> None:
        return None

    def webhook_instructions(self, previews: bool) -> str:
        return ""

    def change_access(self, target: ChangeTarget) -> ChangeAccess:
        raise _no_changes(self)

    def read_source_tree(self, target: ChangeTarget):
        raise _no_changes(self)

    def find_fix_pull_request(self, target: ChangeTarget, branch: str) -> PullRequestLink | None:
        raise _no_changes(self)

    def branch_exists(self, target: ChangeTarget, branch: str) -> bool:
        raise _no_changes(self)

    def create_branch(self, target: ChangeTarget, branch: str, from_sha: str) -> None:
        raise _no_changes(self)

    def commit_files(self, target: ChangeTarget, branch: str, parent_sha: str, files, message: str) -> str:
        raise _no_changes(self)

    def delete_branch(self, target: ChangeTarget, branch: str) -> None:
        raise _no_changes(self)

    def create_pull_request(self, target: ChangeTarget, branch: str, title: str, body: str) -> PullRequestLink:
        raise _no_changes(self)


def _no_changes(provider: "SourceProvider") -> SourceLookupError:
    return SourceLookupError("fix_changes_unsupported", f"Launchpad cannot raise pull requests on {provider.label} yet.", 400)
