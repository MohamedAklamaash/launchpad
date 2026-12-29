"""GitHub behind the source-provider port. The behaviour lives where it always did
(aws/github_source.py, api/services/github_repos.py); this class only routes the port to it."""
import hashlib
import hmac
import json

from aws import github_source

from api.services import github_repos
from api.services.pr_preview_event import parse_pull_request_event
from api.sources.port import (
    InvalidWebhookPayload,
    PushRef,
    RepoRef,
    SourceLookupError,
    SourceProvider,
    WebhookDelivery,
)

_GITHUB_BASE = "https://github.com"
_NULL_SHA = "0" * 40


class GitHubSource(SourceProvider):
    id = "github"
    label = "GitHub"
    url_hint = "Only GitHub repositories are supported (https://github.com/<owner>/<repo>)"
    comments_on_pull_requests = True

    def owns_url(self, url: str) -> bool:
        from api.serializers.application import is_github_repo_url

        return is_github_repo_url(url)

    def parse_repo(self, remote_url: str) -> RepoRef:
        owner, repo = github_source.parse_owner_repo(remote_url)
        return RepoRef(base_url=_GITHUB_BASE, path=f"{owner}/{repo}")

    def pull_request_url(self, repo: RepoRef, number: int) -> str:
        return f"{_GITHUB_BASE}/{repo.path}/pull/{number}"

    def validate_connection(self, secret: str, base_url: str) -> str:
        raise SourceLookupError(
            "connect_with_oauth", "GitHub is connected by signing in with GitHub, not with a pasted token.", 400,
        )

    def list_repositories(self, user, query: str, base_url: str | None = None) -> list[dict]:
        token = github_source.get_github_token_for_user(user) if user else None
        return github_repos.list_repositories(user, token, query)

    def inspect_repository(self, user, remote_url: str, branch: str | None) -> dict:
        token = github_source.get_github_token_for_user(user) if user else None
        return github_repos.inspect_repository(token, remote_url, branch)

    def resolve_commit_sha(self, application, ref: str | None) -> str:
        return github_source.resolve_commit_sha(application, ref)

    def fetch_source_tarball(self, application, sha: str, dest_path) -> str:
        return github_source.fetch_source_tarball(application, sha, dest_path)

    def verify_signature(self, headers, body: bytes, secret: str) -> bool:
        header = headers.get("X-Hub-Signature-256", "")
        if not header.startswith("sha256="):
            return False
        expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(header, expected)

    def parse_delivery(self, headers, data, body: bytes) -> WebhookDelivery:
        event = headers.get("X-GitHub-Event", "")
        if event == "ping":
            return WebhookDelivery("ping", event)
        if event not in ("push", "pull_request"):
            return WebhookDelivery("ignored", event)
        payload = _payload(data)
        if event == "pull_request":
            return WebhookDelivery("pull_request", event, pull_request=parse_pull_request_event(payload))
        after = payload.get("after")
        deleted = payload.get("deleted") is True or after == _NULL_SHA
        return WebhookDelivery(
            "push", event, pushes=(PushRef(ref=payload.get("ref", ""), sha=after if isinstance(after, str) else "", deleted=deleted),),
        )

    def webhook_instructions(self, previews: bool) -> str:
        text = (
            "In GitHub: Settings > Webhooks > Add webhook. Paste the URL and secret, "
            "set Content type to application/json, and select the 'Just the push event' trigger."
        )
        if previews:
            text = text.replace(
                "select the 'Just the push event' trigger.",
                "and select 'Let me select individual events': Pushes, plus Pull requests if you turn on previews.",
            )
        return text


def _payload(data) -> dict:
    payload = data if isinstance(data, dict) else {}
    if "ref" not in payload and "payload" in payload:
        try:
            payload = json.loads(payload["payload"])
        except (TypeError, ValueError):
            raise InvalidWebhookPayload("unparseable form payload") from None
        if not isinstance(payload, dict):
            raise InvalidWebhookPayload("unparseable form payload")
    return payload
