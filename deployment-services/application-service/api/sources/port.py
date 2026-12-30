"""The source-provider port: everything the platform needs from a place a repository lives.

One implementation per provider (`github.py`, `gitlab.py`, `bitbucket.py`), looked up through
`registry.py`. Callers (views, builders, the webhook handler, previews) never name a provider.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from aws.github_source import SourceFetchError

__all__ = [
    "InvalidWebhookPayload", "PushRef", "RepoRef", "SourceFetchError", "SourceLookupError",
    "SourceProvider", "WebhookDelivery",
]


class SourceLookupError(Exception):
    """A provider call failed in a way the caller should show, with a stable code."""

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
    """A verified delivery reduced to what the deploy path needs. `kind` is ping, push,
    pull_request or ignored; `event` is the provider's own event name, echoed when ignored."""
    kind: str
    event: str = ""
    pushes: tuple[PushRef, ...] = ()
    pull_request: object | None = None
    extra: dict = field(default_factory=dict)


class SourceProvider(ABC):
    id: str
    label: str
    url_hint: str
    comments_on_pull_requests = False

    @abstractmethod
    def owns_url(self, url: str) -> bool:
        """True when this provider can plausibly host the repository at `url`."""

    @abstractmethod
    def parse_repo(self, remote_url: str) -> RepoRef:
        """Raises SourceFetchError when the URL is not a repository of this provider."""

    @abstractmethod
    def pull_request_url(self, repo: RepoRef, number: int) -> str: ...

    def normalize_connection(self, base_url: str | None, token: str, username: str | None) -> tuple[str, str]:
        """The (base_url, secret) to validate and store for what the user pasted."""
        raise SourceLookupError(
            "connect_with_oauth", f"{self.label} is connected by signing in, not with a pasted token.", 400,
        )

    def connections(self, user) -> list[dict]:
        """What the user has connected on this provider, never including a token."""
        from api.sources import credentials

        return [
            {"provider": self.id, "base_url": c.base_url, "account_label": c.account_label,
             "created_at": c.created_at.isoformat(), "status": c.status, "auth": c.token_kind}
            for c in credentials.for_provider(user, self.id)
        ]

    def dependent_applications(self, user, base_url: str | None) -> list[dict]:
        """The user's applications that deploy from this provider (on this host, when given):
        what stops building from pushes when the connection is removed."""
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
        """Hosts to list repositories from for the merged picker: one per connection."""
        return [c["base_url"] for c in self.connections(user)]

    @abstractmethod
    def validate_connection(self, secret: str, base_url: str) -> str:
        """Live check of a pasted token. Returns the account label; raises SourceLookupError."""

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
        """Raises InvalidWebhookPayload for a verified delivery that cannot be read."""

    def complete_pull_request(self, application, event):
        """Fills in what the provider's pull request payload leaves out (Bitbucket sends a short
        head hash). Returns the event, possibly replaced."""
        return event

    def comment_on_pull_request(self, application, number: int, body: str) -> int | None:
        """Posts `body` on the pull (merge) request with the application owner's stored credential.
        Returns the provider's numeric comment id, or None when nothing was posted (no credential,
        a provider error). Only called when `comments_on_pull_requests` is set."""
        return None

    def register_webhook(self, application, url: str, secret: str) -> str | None:
        """Creates the push (and pull request) webhook through the API. Returns its id, or None
        when the provider or the stored token cannot do it and the user must add it by hand."""
        return None

    def delete_webhook(self, application, hook_id: str) -> None:
        return None

    def webhook_instructions(self, previews: bool) -> str:
        return ""
