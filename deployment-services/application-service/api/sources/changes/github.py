"""Raising a pull request on GitHub: the git-data API (blobs inline in a tree, a commit, a ref) so a file
mode can change, branch refs created and moved forward only, never forced. The author is the
authenticated account, which GitHub fills in when the commit names none."""
import base64
import logging
from urllib.parse import quote

from aws import github_source

from api.fixes.model import SourceTree
from api.sources import lookup
from api.sources.changes import demo
from api.sources.changes.common import MAX_FILE_BYTES, expect, refused_write
from api.sources.port import (
    ChangeAccess,
    ChangeTarget,
    PullRequestLink,
    SourceLookupError,
)

logger = logging.getLogger(__name__)

WRITE_SCOPES = ("repo",)
PUBLIC_WRITE_SCOPES = ("repo", "public_repo")


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}


def _scopes(response) -> set[str] | None:
    raw = response.headers.get("X-OAuth-Scopes")
    return None if raw is None else {s.strip() for s in raw.split(",") if s.strip()}


class GitHubChanges:
    can_propose_changes = True
    can_set_file_mode = True

    def _token(self, target: ChangeTarget) -> str:
        token = github_source.get_github_token_for_user(target.user)
        if token is None:
            raise SourceLookupError("source_not_connected", "Sign in with GitHub to let Launchpad open a pull request.", 409)
        return token

    def _call(self, target: ChangeTarget, method: str, path: str, **kwargs):
        url = f"{github_source.GITHUB_API_BASE}/repos/{target.repo.path}{path}"
        return lookup.call(self.label, method, url, headers=_headers(self._token(target)), **kwargs)

    def _json(self, response):
        return lookup.json_body(self.label, response)

    def change_access(self, target: ChangeTarget) -> ChangeAccess:
        if lookup.demo_mode():
            return demo.access()
        try:
            token = self._token(target)
            who = lookup.call(self.label, "GET", f"{github_source.GITHUB_API_BASE}/user", headers=_headers(token))
        except SourceLookupError as e:
            return ChangeAccess(False, reason=e.code, message=str(e), reconnect="oauth")
        scopes, login = _scopes(who), str(self._json(who).get("login") or "")
        repo = self._call(target, "GET", "")
        if repo.status_code != 200:
            repo.close()
            return ChangeAccess(False, login, "repo_not_found", "GitHub cannot see this repository with the stored sign-in.", "oauth")
        meta = self._json(repo)
        return self._verdict(meta, scopes, login)

    def _verdict(self, meta: dict, scopes: set[str] | None, login: str) -> ChangeAccess:
        needed = PUBLIC_WRITE_SCOPES if not meta.get("private") else WRITE_SCOPES
        if scopes is not None and not scopes.intersection(needed):
            return ChangeAccess(
                False, login, "fix_write_scope_missing",
                f"This GitHub sign-in only has the {', '.join(sorted(scopes)) or 'no'} permissions. Opening a pull request needs repo access.",
                "oauth",
            )
        if meta.get("archived"):
            return ChangeAccess(False, login, "fix_repo_archived", "This repository is archived, so nothing can be pushed to it.")
        if not (meta.get("permissions") or {}).get("push"):
            return ChangeAccess(False, login, "fix_no_push_access", "Your GitHub account cannot push to this repository.")
        return ChangeAccess(True, login)

    def read_source_tree(self, target: ChangeTarget):
        if lookup.demo_mode():
            return demo.tree(target)
        branch = target.branch or self._default_branch(target)
        head = self._call(target, "GET", f"/branches/{quote(branch, safe='')}")
        if head.status_code != 200:
            head.close()
            raise SourceLookupError("branch_not_found", f"Branch {branch} does not exist in this repository.", 404)
        sha = str(self._json(head).get("commit", {}).get("sha") or "")
        listing = self._call(target, "GET", f"/git/trees/{sha}", params={"recursive": "1"})
        if listing.status_code != 200:
            listing.close()
            raise SourceLookupError("source_error", "GitHub did not list the repository files.")
        blobs = [e for e in self._json(listing).get("tree") or [] if isinstance(e, dict) and e.get("type") == "blob"]
        modes = {e["path"]: str(e.get("mode") or "") for e in blobs}
        return SourceTree(frozenset(modes), lambda path: self._read(target, sha, path), modes, sha, branch)

    def _default_branch(self, target: ChangeTarget) -> str:
        meta = self._call(target, "GET", "")
        if meta.status_code != 200:
            meta.close()
            raise SourceLookupError("repo_not_found", "GitHub returned no repository here.", 404)
        return str(self._json(meta).get("default_branch") or "main")

    def _read(self, target: ChangeTarget, sha: str, path: str) -> str | None:
        response = self._call(target, "GET", f"/contents/{quote(path, safe='/')}", params={"ref": sha})
        if response.status_code != 200:
            response.close()
            return None
        body = self._json(response)
        raw = body.get("content") if isinstance(body, dict) else None
        if not isinstance(raw, str) or int(body.get("size") or 0) > MAX_FILE_BYTES:
            return None
        return base64.b64decode(raw).decode("utf-8", errors="replace")

    def branch_exists(self, target: ChangeTarget, branch: str) -> bool:
        if lookup.demo_mode():
            return demo.find(target, branch) is not None
        response = self._call(target, "GET", f"/git/ref/heads/{quote(branch, safe='/')}")
        found = response.status_code == 200
        response.close()
        return found

    def find_fix_pull_request(self, target: ChangeTarget, branch: str) -> PullRequestLink | None:
        if lookup.demo_mode():
            return demo.find(target, branch)
        owner = target.repo.path.split("/", 1)[0]
        response = self._call(target, "GET", "/pulls", params={"head": f"{owner}:{branch}", "state": "open"})
        if response.status_code != 200:
            response.close()
            return None
        pulls = self._json(response)
        first = pulls[0] if isinstance(pulls, list) and pulls else None
        return PullRequestLink(int(first["number"]), str(first["html_url"]), created=False) if first else None

    def create_branch(self, target: ChangeTarget, branch: str, from_sha: str) -> None:
        if lookup.demo_mode():
            return
        response = self._call(target, "POST", "/git/refs", json={"ref": f"refs/heads/{branch}", "sha": from_sha})
        expect(self.label, response, (201,), "create the branch").close()

    def commit_files(self, target: ChangeTarget, branch: str, parent_sha: str, files, message: str) -> str:
        if lookup.demo_mode():
            return demo.DEMO_SHA
        commit = self._json(expect(self.label, self._call(target, "GET", f"/git/commits/{parent_sha}"), (200,), "read the base commit"))
        entries = [self._entry(target, parent_sha, f) for f in files]
        tree = self._json(expect(
            self.label, self._call(target, "POST", "/git/trees", json={"base_tree": commit["tree"]["sha"], "tree": entries}),
            (201,), "write the files",
        ))
        made = self._json(expect(
            self.label, self._call(target, "POST", "/git/commits", json={"message": message, "tree": tree["sha"], "parents": [parent_sha]}),
            (201,), "write the commit",
        ))
        moved = self._call(target, "PATCH", f"/git/refs/heads/{quote(branch, safe='/')}", json={"sha": made["sha"], "force": False})
        expect(self.label, moved, (200,), "update the branch").close()
        return str(made["sha"])

    def _entry(self, target: ChangeTarget, parent_sha: str, file) -> dict:
        if file.content is not None:
            return {"path": file.path, "mode": file.mode, "type": "blob", "content": file.content}
        existing = self._json(expect(
            self.label, self._call(target, "GET", f"/contents/{quote(file.path, safe='/')}", params={"ref": parent_sha}),
            (200,), "read the file",
        ))
        return {"path": file.path, "mode": file.mode, "type": "blob", "sha": existing["sha"]}

    def delete_branch(self, target: ChangeTarget, branch: str) -> None:
        if lookup.demo_mode():
            return
        try:
            self._call(target, "DELETE", f"/git/refs/heads/{quote(branch, safe='/')}").close()
        except SourceLookupError as e:
            logger.warning("Could not remove the unused branch %s: %s", branch, e.code)

    def create_pull_request(self, target: ChangeTarget, branch: str, title: str, body: str) -> PullRequestLink:
        if lookup.demo_mode():
            return demo.open_request(target, branch, self.pull_request_url)
        payload = {"title": title, "head": branch, "base": target.branch, "body": body, "maintainer_can_modify": True}
        response = self._call(target, "POST", "/pulls", json=payload)
        if response.status_code == 422:
            response.close()
            existing = self.find_fix_pull_request(target, branch)
            if existing is not None:
                return existing
            raise refused_write(self.label, 422, "open the pull request")
        made = self._json(expect(self.label, response, (201,), "open the pull request"))
        return PullRequestLink(int(made["number"]), str(made["html_url"]))
