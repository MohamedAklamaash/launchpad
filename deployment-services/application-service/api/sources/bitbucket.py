"""Bitbucket Cloud behind the source-provider port, over REST API 2.0 with a pasted token: a
repository or workspace access token (Bearer) or an Atlassian API token with the account email
(Basic). Docs: docs/SOURCE_PROVIDERS.md."""
import base64
import dataclasses
import hashlib
import hmac
import logging
import os
import re
from urllib.parse import quote, urlsplit

from api.services.pr_preview_event import PullRequestEvent
from api.sources import credentials, inspection, lookup, safe_http
from api.sources.changes.bitbucket import BitbucketChanges
from api.sources.port import (
    PushRef,
    RepoRef,
    SourceFetchError,
    SourceLookupError,
    SourceProvider,
    WebhookDelivery,
)

logger = logging.getLogger(__name__)

API_ENV = "CLOUD_API_ENDPOINT_URL_BITBUCKET_API"
WEB_ENV = "CLOUD_API_ENDPOINT_URL_BITBUCKET_WEB"
DEFAULT_API = "https://api.bitbucket.org/2.0"
DEFAULT_WEB = "https://bitbucket.org"
_SEGMENT = re.compile(r"^[A-Za-z0-9_.-]+$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
MAX_TREE_PAGES = 8
PR_EVENTS = {
    "pullrequest:created": "opened",
    "pullrequest:updated": "synchronize",
    "pullrequest:fulfilled": "closed",
    "pullrequest:rejected": "closed",
}
WEBHOOK_EVENTS = ["repo:push", *PR_EVENTS]


def _api() -> str:
    return os.environ.get(API_ENV, "").strip().rstrip("/") or DEFAULT_API


def _web() -> str:
    return os.environ.get(WEB_ENV, "").strip().rstrip("/") or DEFAULT_WEB


def _headers(secret: str | None) -> dict:
    if not secret:
        return {}
    if ":" in secret:
        return {"Authorization": "Basic " + base64.b64encode(secret.encode()).decode()}
    return {"Authorization": f"Bearer {secret}"}


def compose_secret(token: str, username: str | None) -> str:
    return f"{username.strip()}:{token}" if (username or "").strip() else token


def _repo_path(repo: RepoRef) -> str:
    workspace, slug = repo.path.split("/", 1)
    return f"/repositories/{quote(workspace, safe='')}/{quote(slug, safe='')}"


def _summary(r: dict) -> dict:
    links = r.get("links") if isinstance(r.get("links"), dict) else {}
    html = links.get("html") if isinstance(links.get("html"), dict) else {}
    main = r.get("mainbranch") if isinstance(r.get("mainbranch"), dict) else {}
    return {
        "full_name": r.get("full_name"),
        "html_url": html.get("href"),
        "default_branch": main.get("name") or "main",
        "private": bool(r.get("is_private")),
        "description": (r.get("description") or "")[:140],
        "pushed_at": r.get("updated_on"),
    }


class BitbucketSource(BitbucketChanges, SourceProvider):
    id = "bitbucket"
    label = "Bitbucket"
    comments_on_pull_requests = True
    url_hint = "Use the repository's https URL, like https://bitbucket.org/<workspace>/<repo>"

    def owns_url(self, url: str) -> bool:
        try:
            self.parse_repo(url)
        except SourceFetchError:
            return False
        return True

    def parse_repo(self, remote_url: str) -> RepoRef:
        parts = urlsplit((remote_url or "").strip())
        web = urlsplit(_web())
        if (parts.scheme not in safe_http.allowed_schemes() or (parts.hostname or "").lower() != web.hostname
                or parts.port != web.port):
            raise SourceFetchError("A Bitbucket repository URL must be https://bitbucket.org/<workspace>/<repo>")
        segments = [p for p in parts.path.strip("/").removesuffix(".git").split("/") if p][:2]
        if len(segments) < 2 or not all(_SEGMENT.match(s) for s in segments):
            raise SourceFetchError("Could not parse a Bitbucket workspace/repo from the configured remote URL")
        return RepoRef(base_url=_web(), path="/".join(segments))

    def pull_request_url(self, repo: RepoRef, number: int) -> str:
        return f"{repo.base_url}/{repo.path}/pull-requests/{number}"

    def normalize_connection(self, base_url, token, username):
        return _web(), compose_secret(token, username)

    def validate_connection(self, secret: str, base_url: str) -> str:
        if lookup.demo_mode():
            return "demo-user"
        headers = _headers(secret)
        response = lookup.call(self.label, "GET", f"{_api()}/user", headers=headers, connecting=True)
        if response.status_code == 200:
            body = lookup.json_body(self.label, response)
            return str(body.get("nickname") or body.get("display_name") or "")
        status = response.status_code
        response.close()
        if status == 403:
            return self._validate_by_listing(headers)
        raise SourceLookupError("invalid_token", f"Bitbucket did not accept this token (status {status}).", 400)

    def _validate_by_listing(self, headers: dict) -> str:
        """Repository and workspace access tokens cannot read /user; they can still list repositories."""
        response = lookup.call(self.label, "GET", f"{_api()}/repositories", headers=headers,
                               params={"role": "member", "pagelen": 1}, connecting=True)
        status = response.status_code
        response.close()
        if status != 200:
            raise SourceLookupError(
                "missing_scopes",
                "Bitbucket accepted this token but it cannot read repositories. Give it read access to "
                "repositories and webhooks.", 400,
            )
        return "access token"

    def list_repositories(self, user, query: str, base_url: str | None = None) -> list[dict]:
        credential = credentials.pick(user, self.id, base_url)
        if lookup.demo_mode():
            repos = inspection.mock_repositories(_web(), "you")
            q = (query or "").strip().lower()
            return [r for r in repos if q in r["full_name"].lower() or q in r["description"].lower()] if q else repos
        secret = credentials.open_secret(credential)
        if secret is None:
            raise SourceLookupError("source_not_connected", "Connect Bitbucket with an access token to list your repositories.", 409)
        params = {"role": "contributor", "sort": "-updated_on", "pagelen": inspection.MAX_REPOS}
        needle = (query or "").replace('"', "").strip()
        if needle:
            params["q"] = f'name ~ "{needle}"'
        response = lookup.call(self.label, "GET", f"{_api()}/repositories", headers=_headers(secret), params=params)
        if response.status_code != 200:
            status = response.status_code
            response.close()
            raise SourceLookupError("source_error", f"Bitbucket returned status {status} listing repositories")
        values = lookup.json_body(self.label, response).get("values") or []
        return [_summary(r) for r in values if isinstance(r, dict)]

    def inspect_repository(self, user, remote_url: str, branch: str | None) -> dict:
        repo = self.parse_repo(remote_url)
        if lookup.demo_mode():
            return inspection.mock_inspection(repo.path, branch)
        secret = credentials.secret_for(user, self.id, repo.base_url)
        if secret is None:
            raise SourceLookupError("source_not_connected", "Connect Bitbucket with an access token to inspect repositories.", 409)
        headers, base = _headers(secret), _api() + _repo_path(repo)
        meta = lookup.call(self.label, "GET", base, headers=headers)
        if meta.status_code in (403, 404):
            meta.close()
            raise SourceLookupError("repo_not_found", "Bitbucket returned no repository here. Check the URL, and that the token can read it.", 404)
        if meta.status_code != 200:
            status = meta.status_code
            meta.close()
            raise SourceLookupError("source_error", f"Bitbucket returned status {status} reading the repository")
        main = lookup.json_body(self.label, meta).get("mainbranch")
        default_branch = (main or {}).get("name") or "main"
        ref = (branch or "").strip() or default_branch
        paths = self._tree_paths(base, headers, ref)
        return inspection.summarize(repo.path, default_branch, ref, paths, lambda p: self._raw_file(base, headers, ref, p))

    def _tree_paths(self, base: str, headers: dict, ref: str) -> list[str]:
        paths: list[str] = []
        url, params = f"{base}/src/{quote(ref, safe='')}/", {"max_depth": 3, "pagelen": 100}
        for _ in range(MAX_TREE_PAGES):
            response = lookup.call(self.label, "GET", url, headers=headers, params=params)
            if response.status_code == 404:
                response.close()
                raise SourceLookupError("branch_not_found", f"Branch {ref} does not exist in this repository.", 404)
            if response.status_code != 200:
                status = response.status_code
                response.close()
                raise SourceLookupError("source_error", f"Bitbucket returned status {status} reading the branch")
            body = lookup.json_body(self.label, response)
            paths += [v["path"] for v in body.get("values") or []
                      if isinstance(v, dict) and v.get("type") == "commit_file" and isinstance(v.get("path"), str)]
            url, params = body.get("next"), None
            if not url or not str(url).startswith(_api()):
                break
        return paths

    def _raw_file(self, base: str, headers: dict, ref: str, path: str) -> str | None:
        response = lookup.call(self.label, "GET", f"{base}/src/{quote(ref, safe='')}/{quote(path, safe='/')}", headers=headers)
        if response.status_code != 200:
            response.close()
            return None
        try:
            return safe_http.read_capped(response, 256 * 1024).decode("utf-8", errors="replace")
        except safe_http.UnsafeUrlError:
            return None

    def _repo_and_secret(self, application) -> tuple[RepoRef, str | None]:
        repo = self.parse_repo(application.project_remote_url)
        return repo, credentials.secret_for(application.user, self.id, repo.base_url)

    def resolve_commit_sha(self, application, ref: str | None) -> str:
        if lookup.demo_mode():
            return lookup.mock_sha(application, ref)
        repo, secret = self._repo_and_secret(application)
        target = ref or getattr(application, "project_branch", None)
        if not target:
            raise SourceFetchError("No ref or branch configured to resolve a commit SHA")
        if _SHA.fullmatch(target):
            return target
        try:
            response = lookup.call(self.label, "GET", f"{_api()}{_repo_path(repo)}/refs/branches/{quote(target, safe='')}",
                                   headers=_headers(secret))
        except SourceLookupError as e:
            raise SourceFetchError(str(e)) from None
        if response.status_code in (403, 404):
            response.close()
            raise SourceFetchError(f"Branch '{target}' not found in {repo.path}, or no access")
        if response.status_code != 200:
            status = response.status_code
            response.close()
            raise SourceFetchError(f"Bitbucket API returned status {status} resolving {repo.path}@{target}")
        try:
            body = lookup.json_body(self.label, response)
        except SourceLookupError as e:
            raise SourceFetchError(str(e)) from None
        sha = str(((body.get("target") or {}).get("hash")) or "")
        if not _SHA.fullmatch(sha):
            raise SourceFetchError(f"Bitbucket did not return a valid commit SHA for {repo.path}@{target}")
        return sha

    def fetch_source_tarball(self, application, sha: str, dest_path) -> str:
        if not _SHA.fullmatch(sha or ""):
            raise SourceFetchError("Invalid commit SHA: must be exactly 40 lowercase hex characters")
        if lookup.demo_mode():
            return lookup.mock_archive(application, sha, dest_path)
        repo, secret = self._repo_and_secret(application)
        url = f"{_web()}/{quote(repo.path, safe='/')}/get/{sha}.tar.gz"
        return lookup.download_archive(self.label, url, _headers(secret), dest_path, f"for {repo.path}@{sha}")

    def verify_signature(self, headers, body: bytes, secret: str) -> bool:
        header = headers.get("X-Hub-Signature", "")
        if not header.startswith("sha256="):
            return False
        expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(header, expected)

    def parse_delivery(self, headers, data, body: bytes) -> WebhookDelivery:
        event = headers.get("X-Event-Key", "")
        payload = data if isinstance(data, dict) else {}
        if event == "diagnostics:ping":
            return WebhookDelivery("ping", event)
        if event == "repo:push":
            return WebhookDelivery("push", event, pushes=tuple(_pushes(payload)))
        if event in PR_EVENTS:
            return WebhookDelivery("pull_request", event, pull_request=_pull_request_event(event, payload))
        return WebhookDelivery("ignored", event)

    def complete_pull_request(self, application, event):
        if event is None or not event.builds or not event.head_ref:
            return event
        if _is_update_without_new_commit(application, event):
            return dataclasses.replace(event, action="edited")
        if _SHA.fullmatch(event.head_sha):
            return event
        try:
            return dataclasses.replace(event, head_sha=self.resolve_commit_sha(application, event.head_ref))
        except SourceFetchError:
            return event

    def comment_on_pull_request(self, application, number: int, body: str) -> int | None:
        if lookup.demo_mode():
            return None
        repo, token = self._repo_and_secret(application)
        if token is None:
            logger.info("Application %s: the owner has no Bitbucket token; not commenting", application.id)
            return None
        url = f"{_api()}{_repo_path(repo)}/pullrequests/{number}/comments"
        return lookup.post_comment(self.label, url, _headers(token), {"content": {"raw": body}})

    def register_webhook(self, application, url: str, secret: str) -> str | None:
        if lookup.demo_mode():
            return None
        repo, token = self._repo_and_secret(application)
        if token is None:
            return None
        body = {"description": "Launchpad", "url": url, "active": True, "secret": secret, "events": WEBHOOK_EVENTS}
        try:
            response = lookup.call(self.label, "POST", f"{_api()}{_repo_path(repo)}/hooks", headers=_headers(token), json=body)
        except SourceLookupError as e:
            logger.info("Bitbucket webhook not registered for %s: %s", application.id, e.code)
            return None
        if response.status_code != 201:
            logger.info("Bitbucket webhook not registered for %s: status %s", application.id, response.status_code)
            response.close()
            return None
        try:
            uuid = lookup.json_body(self.label, response).get("uuid")
        except SourceLookupError:
            return None
        return uuid if isinstance(uuid, str) and uuid else None

    def delete_webhook(self, application, hook_id: str) -> None:
        if lookup.demo_mode() or not hook_id:
            return
        repo, token = self._repo_and_secret(application)
        if token is None:
            return
        try:
            lookup.call(self.label, "DELETE", f"{_api()}{_repo_path(repo)}/hooks/{quote(hook_id, safe='')}",
                        headers=_headers(token)).close()
        except SourceLookupError as e:
            logger.info("Bitbucket webhook %s not deleted for %s: %s", hook_id, application.id, e.code)

    def webhook_instructions(self, previews: bool) -> str:
        text = (
            "In Bitbucket: Repository settings > Webhooks > Add webhook. Paste the URL, put the secret in "
            "'Secret', choose 'Choose from a full list of triggers' and tick Repository: Push"
        )
        return text + (" and the Pull request events Created, Updated, Merged and Declined." if previews else ".")


def _pushes(payload: dict):
    push = payload.get("push") if isinstance(payload.get("push"), dict) else {}
    for change in push.get("changes") or []:
        if not isinstance(change, dict):
            continue
        new, old = change.get("new"), change.get("old")
        if isinstance(new, dict) and new.get("type") == "branch" and isinstance(new.get("name"), str):
            target = new.get("target") if isinstance(new.get("target"), dict) else {}
            yield PushRef(f"refs/heads/{new['name']}", str(target.get("hash") or ""), False)
        elif new is None and isinstance(old, dict) and old.get("type") == "branch" and isinstance(old.get("name"), str):
            yield PushRef(f"refs/heads/{old['name']}", "", True)


def _is_update_without_new_commit(application, event) -> bool:
    """pullrequest:updated fires for any edit (title, description, reviewers), not only new commits, and
    its source hash is a short prefix: an update whose head is the one the preview already built is an edit."""
    from api.models.pr_preview import PullRequestPreview

    if event.action != "synchronize" or len(event.head_sha) < 7:
        return False
    return PullRequestPreview.objects.filter(
        parent=application, pr_number=event.number, head_sha__startswith=event.head_sha,
    ).exists()


def _section(value) -> dict:
    return value if isinstance(value, dict) else {}


def _pull_request_event(key: str, payload: dict):
    pr = _section(payload.get("pullrequest"))
    number = pr.get("id")
    if not isinstance(number, int) or isinstance(number, bool) or number <= 0:
        return None
    source, dest = _section(pr.get("source")), _section(pr.get("destination"))
    src_repo, dst_repo = _section(source.get("repository")), _section(dest.get("repository"))
    return PullRequestEvent(
        action=PR_EVENTS[key], number=number, title=str(pr.get("title") or "")[:255],
        head_ref=str(_section(source.get("branch")).get("name") or ""),
        head_sha=str(_section(source.get("commit")).get("hash") or ""),
        base_ref=str(_section(dest.get("branch")).get("name") or ""),
        head_repo=_text(src_repo.get("full_name")), head_repo_id=_text(src_repo.get("uuid")),
        base_repo=_text(dst_repo.get("full_name")), base_repo_id=_text(dst_repo.get("uuid")),
        merged=key == "pullrequest:fulfilled",
    )


def _text(value) -> str | None:
    return value if isinstance(value, str) and value else None
