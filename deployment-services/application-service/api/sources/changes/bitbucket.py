"""Raising a pull request on Bitbucket Cloud: a branch ref, then the `src` endpoint with the new parent so
the commit only lands on the head it was built from. Bitbucket's `src` has no file-mode field, so fixes
that change a mode are not offered here. The author is the token's own account."""
import logging
from urllib.parse import quote

from api.fixes.model import SourceTree
from api.sources import credentials, lookup
from api.sources.changes import demo
from api.sources.changes.common import expect, refused_write
from api.sources.port import (
    ChangeAccess,
    ChangeTarget,
    PullRequestLink,
    SourceLookupError,
)

logger = logging.getLogger(__name__)

WRITE_SCOPES = {"pullrequest:write", "repository:write"}


def _module():
    from api.sources import bitbucket

    return bitbucket


class BitbucketChanges:
    can_propose_changes = True
    can_set_file_mode = False

    def _headers(self, target: ChangeTarget) -> dict:
        secret = credentials.secret_for(target.user, self.id, target.repo.base_url)
        if secret is None:
            raise SourceLookupError("source_not_connected", "Connect Bitbucket to let Launchpad open a pull request.", 409)
        return _module()._headers(secret)

    def _repo_url(self, target: ChangeTarget, path: str = "") -> str:
        bb = _module()
        return f"{bb._api()}{bb._repo_path(target.repo)}{path}"

    def _call(self, target: ChangeTarget, method: str, path: str, **kwargs):
        return lookup.call(self.label, method, self._repo_url(target, path), headers=self._headers(target), **kwargs)

    def _json(self, response):
        return lookup.json_body(self.label, response)

    def change_access(self, target: ChangeTarget) -> ChangeAccess:
        if lookup.demo_mode():
            return demo.access()
        bb = _module()
        try:
            who = lookup.call(self.label, "GET", f"{bb._api()}/user", headers=self._headers(target))
            login = str(self._json(who).get("nickname") or "") if who.status_code == 200 else "access token"
            scopes = self._scopes(who)
            repo = self._call(target, "GET", "")
        except SourceLookupError as e:
            return ChangeAccess(False, reason=e.code, message=str(e), reconnect="token")
        if repo.status_code != 200:
            repo.close()
            return ChangeAccess(False, login, "repo_not_found", "Bitbucket cannot see this repository with the stored token.", "token")
        repo.close()
        if scopes is not None and not WRITE_SCOPES <= scopes:
            return ChangeAccess(
                False, login, "fix_write_scope_missing",
                "This token cannot write. Opening a pull request needs the repository:write and pullrequest:write scopes.", "token",
            )
        return ChangeAccess(True, login)

    def _scopes(self, response) -> set[str] | None:
        raw = response.headers.get("X-OAuth-Scopes")
        response.close()
        return None if raw is None else {s.strip() for s in raw.split(",") if s.strip()}

    def read_source_tree(self, target: ChangeTarget):
        if lookup.demo_mode():
            return demo.tree(target)
        repo = self._call(target, "GET", "")
        if repo.status_code != 200:
            repo.close()
            raise SourceLookupError("repo_not_found", "Bitbucket returned no repository here.", 404)
        branch = target.branch or str((self._json(repo).get("mainbranch") or {}).get("name") or "main")
        head = self._call(target, "GET", f"/refs/branches/{quote(branch, safe='')}")
        if head.status_code != 200:
            head.close()
            raise SourceLookupError("branch_not_found", f"Branch {branch} does not exist in this repository.", 404)
        sha = str((self._json(head).get("target") or {}).get("hash") or "")
        headers, base = self._headers(target), self._repo_url(target)
        paths = self._tree_paths(base, headers, sha)
        return SourceTree(
            frozenset(paths), lambda path: self._raw_file(base, headers, sha, path), {}, sha, branch,
        )

    def branch_exists(self, target: ChangeTarget, branch: str) -> bool:
        if lookup.demo_mode():
            return demo.find(target, branch) is not None
        response = self._call(target, "GET", f"/refs/branches/{quote(branch, safe='')}")
        found = response.status_code == 200
        response.close()
        return found

    def find_fix_pull_request(self, target: ChangeTarget, branch: str) -> PullRequestLink | None:
        if lookup.demo_mode():
            return demo.find(target, branch)
        query = {"q": f'source.branch.name="{branch}"', "state": "OPEN"}
        response = self._call(target, "GET", "/pullrequests", params=query)
        if response.status_code != 200:
            response.close()
            return None
        values = self._json(response).get("values") or []
        return PullRequestLink(int(values[0]["id"]), _html(values[0]), created=False) if values else None

    def create_branch(self, target: ChangeTarget, branch: str, from_sha: str) -> None:
        if lookup.demo_mode():
            return
        response = self._call(target, "POST", "/refs/branches", json={"name": branch, "target": {"hash": from_sha}})
        expect(self.label, response, (201,), "create the branch").close()

    def commit_files(self, target: ChangeTarget, branch: str, parent_sha: str, files, message: str) -> str:
        if lookup.demo_mode():
            return demo.DEMO_SHA
        if any(f.content is None for f in files):
            raise SourceLookupError("fix_changes_unsupported", "Bitbucket cannot change a file mode.", 400)
        form = {"message": message, "branch": branch, "parents": parent_sha, **{f.path: f.content for f in files}}
        response = expect(self.label, self._call(target, "POST", "/src", data=form), (201,), "write the commit")
        location = response.headers.get("Location", "")
        response.close()
        return location.rstrip("/").rsplit("/", 1)[-1]

    def delete_branch(self, target: ChangeTarget, branch: str) -> None:
        if lookup.demo_mode():
            return
        try:
            self._call(target, "DELETE", f"/refs/branches/{quote(branch, safe='')}").close()
        except SourceLookupError as e:
            logger.warning("Could not remove the unused branch %s: %s", branch, e.code)

    def create_pull_request(self, target: ChangeTarget, branch: str, title: str, body: str) -> PullRequestLink:
        if lookup.demo_mode():
            return demo.open_request(target, branch, self.pull_request_url)
        payload = {
            "title": title, "description": body, "close_source_branch": True,
            "source": {"branch": {"name": branch}}, "destination": {"branch": {"name": target.branch}},
        }
        response = self._call(target, "POST", "/pullrequests", json=payload)
        if response.status_code in (400, 409):
            response.close()
            existing = self.find_fix_pull_request(target, branch)
            if existing is not None:
                return existing
            raise refused_write(self.label, response.status_code, "open the pull request")
        made = self._json(expect(self.label, response, (201,), "open the pull request"))
        return PullRequestLink(int(made["id"]), _html(made))


def _html(pull: dict) -> str:
    return str(((pull.get("links") or {}).get("html") or {}).get("href") or "")
