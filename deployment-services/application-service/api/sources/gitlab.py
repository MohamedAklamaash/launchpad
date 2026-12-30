"""GitLab (gitlab.com and self-managed) behind the source-provider port, over the REST API v4 with a
pasted access token. Docs: docs/SOURCE_PROVIDERS.md."""
import hmac
import logging
import re
from urllib.parse import quote, urlsplit

from api.services.pr_preview_event import PullRequestEvent
from api.sources import credentials, inspection, lookup, safe_http
from api.sources.changes.gitlab import GitLabChanges
from api.sources.port import (
    PushRef,
    RepoRef,
    SourceFetchError,
    SourceLookupError,
    SourceProvider,
    WebhookDelivery,
)

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://gitlab.com"
_SEGMENT = re.compile(r"^[A-Za-z0-9_.-]+$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_NULL_SHA = "0" * 40
_REQUIRED_SCOPE_SETS = (("api",), ("read_api", "read_repository"))
MAX_TREE_PAGES = 5


def normalize_base_url(raw: str | None) -> str:
    value = (raw or "").strip() or DEFAULT_BASE_URL
    parts = urlsplit(value if "://" in value else f"https://{value}")
    if parts.scheme not in safe_http.allowed_schemes() or not parts.hostname:
        raise SourceLookupError("base_url_not_allowed", "The GitLab address must be an https URL.", 400)
    if parts.username or parts.password or parts.path.strip("/") or parts.query or parts.fragment:
        raise SourceLookupError(
            "base_url_not_allowed",
            "Use only the GitLab address, like https://gitlab.example.com (no path, no credentials).", 400,
        )
    host = parts.hostname.lower()
    try:
        port = parts.port
    except ValueError:
        raise SourceLookupError("base_url_not_allowed", "The GitLab address has an invalid port.", 400) from None
    return f"{parts.scheme}://{host}" + (f":{port}" if port and port != {"https": 443, "http": 80}[parts.scheme] else "")


def _api(repo_base: str, path: str) -> str:
    return f"{repo_base}/api/v4{path}"


def _headers(secret: str | None) -> dict:
    return {"Authorization": f"Bearer {secret}"} if secret else {}


def _project_id(repo: RepoRef) -> str:
    return quote(repo.path, safe="")


def _summary(project: dict) -> dict:
    return {
        "full_name": project.get("path_with_namespace"),
        "html_url": project.get("web_url"),
        "default_branch": project.get("default_branch") or "main",
        "private": project.get("visibility") != "public",
        "description": (project.get("description") or "")[:140],
        "pushed_at": project.get("last_activity_at"),
    }


class GitLabSource(GitLabChanges, SourceProvider):
    id = "gitlab"
    label = "GitLab"
    comments_on_pull_requests = True
    change_request_noun = "merge request"
    url_hint = "Use the project's https URL, like https://gitlab.com/<group>/<project>"

    def owns_url(self, url: str) -> bool:
        try:
            self.parse_repo(url)
        except SourceFetchError:
            return False
        return True

    def parse_repo(self, remote_url: str) -> RepoRef:
        url = (remote_url or "").strip()
        parts = urlsplit(url)
        if parts.scheme not in safe_http.allowed_schemes() or not parts.hostname:
            raise SourceFetchError("A GitLab repository URL must be https://<host>/<group>/<project>")
        path = parts.path.split("/-/", 1)[0].strip("/").removesuffix(".git")
        segments = [p for p in path.split("/") if p]
        if len(segments) < 2 or not all(_SEGMENT.match(s) for s in segments):
            raise SourceFetchError("Could not parse a GitLab group/project from the configured remote URL")
        try:
            base = normalize_base_url(f"{parts.scheme}://{parts.hostname}" + (f":{parts.port}" if parts.port else ""))
        except SourceLookupError as e:
            raise SourceFetchError(str(e)) from None
        return RepoRef(base_url=base, path="/".join(segments))

    def pull_request_url(self, repo: RepoRef, number: int) -> str:
        return f"{repo.base_url}/{repo.path}/-/merge_requests/{number}"

    def normalize_connection(self, base_url, token, username):
        return normalize_base_url(base_url), token

    def validate_connection(self, secret: str, base_url: str) -> str:
        base = normalize_base_url(base_url)
        if lookup.demo_mode():
            return "demo-user"
        response = lookup.call(self.label, "GET", _api(base, "/user"), headers=_headers(secret), connecting=True)
        if response.status_code != 200:
            response.close()
            raise SourceLookupError(
                "invalid_token", f"GitLab did not accept this token (status {response.status_code}).", 400,
            )
        label = str(lookup.json_body(self.label, response).get("username") or "")
        self._require_scopes(base, secret)
        return label

    def _require_scopes(self, base: str, secret: str) -> None:
        response = lookup.call(self.label, "GET", _api(base, "/personal_access_tokens/self"), headers=_headers(secret),
                               connecting=True)
        if response.status_code != 200:
            response.close()
            return
        scopes = set(lookup.json_body(self.label, response).get("scopes") or [])
        if not any(set(needed) <= scopes for needed in _REQUIRED_SCOPE_SETS):
            raise SourceLookupError(
                "missing_scopes",
                "This token needs the read_api and read_repository scopes (or api). It has: "
                f"{', '.join(sorted(scopes)) or 'none'}.", 400,
            )

    def list_repositories(self, user, query: str, base_url: str | None = None) -> list[dict]:
        credential = credentials.pick(user, self.id, base_url)
        if lookup.demo_mode():
            base = credential.base_url if credential else DEFAULT_BASE_URL
            repos = inspection.mock_repositories(base, "you")
            q = (query or "").strip().lower()
            return [r for r in repos if q in r["full_name"].lower() or q in r["description"].lower()] if q else repos
        secret = credentials.open_secret(credential)
        if secret is None:
            raise SourceLookupError("source_not_connected", "Connect GitLab with an access token to list your projects.", 409)
        params = {"membership": "true", "order_by": "last_activity_at", "sort": "desc",
                  "per_page": inspection.MAX_REPOS, "simple": "true"}
        if (query or "").strip():
            params["search"] = query.strip()
        response = lookup.call(self.label, "GET", _api(credential.base_url, "/projects"),
                               headers=_headers(secret), params=params)
        if response.status_code != 200:
            status = response.status_code
            response.close()
            raise SourceLookupError("source_error", f"GitLab returned status {status} listing projects")
        body = lookup.json_body(self.label, response)
        return [_summary(p) for p in body if isinstance(p, dict)]

    def inspect_repository(self, user, remote_url: str, branch: str | None) -> dict:
        repo = self.parse_repo(remote_url)
        if lookup.demo_mode():
            return inspection.mock_inspection(repo.path, branch)
        credential = credentials.find(user, self.id, repo.base_url)
        secret = credentials.open_secret(credential)
        if secret is None:
            raise SourceLookupError("source_not_connected", f"Connect GitLab ({repo.base_url}) with an access token to inspect repositories.", 409)
        headers, project = _headers(secret), _project_id(repo)
        meta = lookup.call(self.label, "GET", _api(repo.base_url, f"/projects/{project}"), headers=headers)
        if meta.status_code == 404:
            meta.close()
            raise SourceLookupError("repo_not_found", "GitLab returned 404 for this project. Check the URL, and that the token can read it.", 404)
        if meta.status_code != 200:
            status = meta.status_code
            meta.close()
            raise SourceLookupError("source_error", f"GitLab returned status {status} reading the project")
        default_branch = lookup.json_body(self.label, meta).get("default_branch") or "main"
        ref = (branch or "").strip() or default_branch
        paths = self._tree_paths(repo, headers, project, ref)
        return inspection.summarize(repo.path, default_branch, ref, paths,
                                    lambda p: self._raw_file(repo, headers, project, p, ref))

    def _tree_paths(self, repo, headers, project, ref) -> list[str]:
        paths: list[str] = []
        for page in range(1, MAX_TREE_PAGES + 1):
            response = lookup.call(
                self.label, "GET", _api(repo.base_url, f"/projects/{project}/repository/tree"), headers=headers,
                params={"ref": ref, "recursive": "true", "per_page": 100, "page": page},
            )
            if response.status_code == 404:
                response.close()
                raise SourceLookupError("branch_not_found", f"Branch {ref} does not exist in this project, or the project has no commits yet.", 404)
            if response.status_code != 200:
                status = response.status_code
                response.close()
                raise SourceLookupError("source_error", f"GitLab returned status {status} reading the branch")
            entries = lookup.json_body(self.label, response)
            paths += [e.get("path", "") for e in entries if isinstance(e, dict) and e.get("type") == "blob"]
            if len(entries) < 100:
                break
        return paths

    def _raw_file(self, repo, headers, project, path, ref) -> str | None:
        response = lookup.call(
            self.label, "GET", _api(repo.base_url, f"/projects/{project}/repository/files/{quote(path, safe='')}/raw"),
            headers=headers, params={"ref": ref},
        )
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
        try:
            response = lookup.call(
                self.label, "GET", _api(repo.base_url, f"/projects/{_project_id(repo)}/repository/commits/{quote(target, safe='')}"),
                headers=_headers(secret),
            )
        except SourceLookupError as e:
            raise SourceFetchError(str(e)) from None
        if response.status_code == 404:
            response.close()
            raise SourceFetchError(f"Branch or commit '{target}' not found in {repo.path}, or no access")
        if response.status_code != 200:
            status = response.status_code
            response.close()
            raise SourceFetchError(f"GitLab API returned status {status} resolving {repo.path}@{target}")
        try:
            sha = str(lookup.json_body(self.label, response).get("id") or "")
        except SourceLookupError as e:
            raise SourceFetchError(str(e)) from None
        if not _SHA.fullmatch(sha):
            raise SourceFetchError(f"GitLab did not return a valid commit SHA for {repo.path}@{target}")
        return sha

    def fetch_source_tarball(self, application, sha: str, dest_path) -> str:
        if not _SHA.fullmatch(sha or ""):
            raise SourceFetchError("Invalid commit SHA: must be exactly 40 lowercase hex characters")
        if lookup.demo_mode():
            return lookup.mock_archive(application, sha, dest_path)
        repo, secret = self._repo_and_secret(application)
        url = _api(repo.base_url, f"/projects/{_project_id(repo)}/repository/archive.tar.gz")
        return lookup.download_archive(
            self.label, f"{url}?sha={sha}", _headers(secret), dest_path, f"for {repo.path}@{sha}",
        )

    def verify_signature(self, headers, body: bytes, secret: str) -> bool:
        presented = headers.get("X-Gitlab-Token", "")
        return bool(presented) and hmac.compare_digest(presented.encode("utf-8"), secret.encode("utf-8"))

    def parse_delivery(self, headers, data, body: bytes) -> WebhookDelivery:
        event = headers.get("X-Gitlab-Event", "")
        payload = data if isinstance(data, dict) else {}
        if event == "Push Hook":
            after = payload.get("after")
            sha = after if isinstance(after, str) else ""
            return WebhookDelivery("push", event, pushes=(PushRef(str(payload.get("ref") or ""), sha, sha == _NULL_SHA),))
        if event == "Merge Request Hook":
            return WebhookDelivery("pull_request", event, pull_request=_merge_request_event(payload))
        return WebhookDelivery("ignored", event)

    def comment_on_pull_request(self, application, number: int, body: str) -> int | None:
        if lookup.demo_mode():
            return None
        repo, token = self._repo_and_secret(application)
        if token is None:
            logger.info("Application %s: the owner has no GitLab token; not commenting", application.id)
            return None
        url = _api(repo.base_url, f"/projects/{_project_id(repo)}/merge_requests/{number}/notes")
        return lookup.post_comment(self.label, url, _headers(token), {"body": body})

    def register_webhook(self, application, url: str, secret: str) -> str | None:
        if lookup.demo_mode():
            return None
        repo, token = self._repo_and_secret(application)
        if token is None:
            return None
        body = {"url": url, "token": secret, "push_events": True, "merge_requests_events": True,
                "enable_ssl_verification": True}
        try:
            response = lookup.call(self.label, "POST", _api(repo.base_url, f"/projects/{_project_id(repo)}/hooks"),
                                   headers=_headers(token), json=body)
        except SourceLookupError as e:
            logger.info("GitLab webhook not registered for %s: %s", application.id, e.code)
            return None
        if response.status_code != 201:
            logger.info("GitLab webhook not registered for %s: status %s", application.id, response.status_code)
            response.close()
            return None
        try:
            hook_id = lookup.json_body(self.label, response).get("id")
        except SourceLookupError:
            return None
        return str(hook_id) if hook_id is not None else None

    def delete_webhook(self, application, hook_id: str) -> None:
        if lookup.demo_mode() or not str(hook_id).isdigit():
            return
        repo, token = self._repo_and_secret(application)
        if token is None:
            return
        try:
            lookup.call(self.label, "DELETE", _api(repo.base_url, f"/projects/{_project_id(repo)}/hooks/{hook_id}"),
                        headers=_headers(token)).close()
        except SourceLookupError as e:
            logger.info("GitLab webhook %s not deleted for %s: %s", hook_id, application.id, e.code)

    def webhook_instructions(self, previews: bool) -> str:
        text = (
            "In GitLab: Settings > Webhooks > Add new webhook. Paste the URL, put the secret in 'Secret token', "
            "and tick 'Push events'"
        )
        return text + (" and 'Merge request events' if you turn on previews." if previews else ".")


def _merge_request_event(payload: dict):
    attrs = payload.get("object_attributes")
    if not isinstance(attrs, dict):
        return None
    iid = attrs.get("iid")
    if not isinstance(iid, int) or isinstance(iid, bool) or iid <= 0:
        return None
    project = payload.get("project") if isinstance(payload.get("project"), dict) else {}
    source = attrs.get("source") if isinstance(attrs.get("source"), dict) else {}
    last_commit = attrs.get("last_commit") if isinstance(attrs.get("last_commit"), dict) else {}
    action = str(attrs.get("action") or "")
    mapped = {"open": "opened", "reopen": "reopened", "close": "closed", "merge": "closed",
              "update": "synchronize" if attrs.get("oldrev") else "edited"}.get(action, action)
    return PullRequestEvent(
        action=mapped, number=iid, title=str(attrs.get("title") or "")[:255],
        head_ref=str(attrs.get("source_branch") or ""), head_sha=str(last_commit.get("id") or ""),
        base_ref=str(attrs.get("target_branch") or ""),
        head_repo=_name(source.get("path_with_namespace")), head_repo_id=_ident(attrs.get("source_project_id")),
        base_repo=_name(project.get("path_with_namespace")), base_repo_id=_ident(attrs.get("target_project_id")),
        merged=attrs.get("state") == "merged" or action == "merge",
    )


def _name(value) -> str | None:
    return value if isinstance(value, str) and value else None


def _ident(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None

