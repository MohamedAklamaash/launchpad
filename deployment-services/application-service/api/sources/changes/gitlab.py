"""Raising a merge request on GitLab (gitlab.com and self-managed): the commits API with `last_commit_id`
so the commit only lands on the head it was built from, `chmod` actions for file modes, and a new branch
for every fix. The author is the token's own account, which GitLab fills in when none is given."""
import logging
from urllib.parse import quote

from api.fixes.model import MODE_EXEC, SourceTree
from api.models.source_credential import SourceCredential
from api.sources import credentials, lookup
from api.sources.changes import demo
from api.sources.changes.common import expect, read_text, refused_write
from api.sources.port import (
    ChangeAccess,
    ChangeTarget,
    PullRequestLink,
    SourceLookupError,
)

logger = logging.getLogger(__name__)

DEVELOPER_ACCESS = 30
MAX_TREE_PAGES = 5


def _module():
    from api.sources import gitlab

    return gitlab


class GitLabChanges:
    can_propose_changes = True
    can_set_file_mode = True

    def _credential(self, target: ChangeTarget):
        credential = credentials.find(target.user, self.id, target.repo.base_url)
        secret = credentials.open_secret(credential)
        if secret is None:
            raise SourceLookupError("source_not_connected", "Connect GitLab to let Launchpad open a merge request.", 409)
        return credential, secret

    def _call(self, target: ChangeTarget, method: str, path: str, **kwargs):
        gl = _module()
        _, secret = self._credential(target)
        url = gl._api(target.repo.base_url, f"/projects/{gl._project_id(target.repo)}{path}")
        return lookup.call(self.label, method, url, headers=gl._headers(secret), **kwargs)

    def _json(self, response):
        return lookup.json_body(self.label, response)

    def change_access(self, target: ChangeTarget) -> ChangeAccess:
        if lookup.demo_mode():
            return demo.access()
        gl = _module()
        try:
            credential, secret = self._credential(target)
            who = lookup.call(self.label, "GET", gl._api(target.repo.base_url, "/user"), headers=gl._headers(secret))
            login = str(self._json(who).get("username") or "") if who.status_code == 200 else ""
            scopes = self._token_scopes(target, secret) if credential.token_kind != SourceCredential.OAUTH else None
            project = self._call(target, "GET", "")
        except SourceLookupError as e:
            return ChangeAccess(False, reason=e.code, message=str(e), reconnect="token")
        if project.status_code != 200:
            project.close()
            return ChangeAccess(False, login, "repo_not_found", "GitLab cannot see this project with the stored token.", "token")
        return self._verdict(self._json(project), scopes, login)

    def _token_scopes(self, target: ChangeTarget, secret: str) -> set[str] | None:
        gl = _module()
        response = lookup.call(
            self.label, "GET", gl._api(target.repo.base_url, "/personal_access_tokens/self"), headers=gl._headers(secret),
        )
        if response.status_code != 200:
            response.close()
            return None
        return set(self._json(response).get("scopes") or [])

    def _verdict(self, project: dict, scopes: set[str] | None, login: str) -> ChangeAccess:
        if scopes is not None and "api" not in scopes:
            return ChangeAccess(
                False, login, "fix_write_scope_missing",
                f"This token has {', '.join(sorted(scopes)) or 'no'} scopes. Opening a merge request needs the api scope.", "token",
            )
        if project.get("archived"):
            return ChangeAccess(False, login, "fix_repo_archived", "This project is archived, so nothing can be pushed to it.")
        access = project.get("permissions") or {}
        levels = [(access.get(k) or {}).get("access_level") or 0 for k in ("project_access", "group_access")]
        if max(levels) < DEVELOPER_ACCESS:
            return ChangeAccess(False, login, "fix_no_push_access", "Your GitLab account is below the Developer role on this project.")
        return ChangeAccess(True, login)

    def read_source_tree(self, target: ChangeTarget):
        if lookup.demo_mode():
            return demo.tree(target)
        project = self._call(target, "GET", "")
        if project.status_code != 200:
            project.close()
            raise SourceLookupError("repo_not_found", "GitLab returned 404 for this project.", 404)
        branch = target.branch or str(self._json(project).get("default_branch") or "main")
        head = self._call(target, "GET", f"/repository/commits/{quote(branch, safe='')}")
        if head.status_code != 200:
            head.close()
            raise SourceLookupError("branch_not_found", f"Branch {branch} does not exist in this project.", 404)
        sha = str(self._json(head).get("id") or "")
        modes = self._tree_modes(target, sha)
        return SourceTree(frozenset(modes), lambda path: self._read(target, sha, path), modes, sha, branch)

    def _tree_modes(self, target: ChangeTarget, sha: str) -> dict[str, str]:
        modes: dict[str, str] = {}
        for page in range(1, MAX_TREE_PAGES + 1):
            response = self._call(
                target, "GET", "/repository/tree", params={"ref": sha, "recursive": "true", "per_page": 100, "page": page},
            )
            if response.status_code != 200:
                response.close()
                raise SourceLookupError("source_error", "GitLab did not list the project files.")
            entries = self._json(response)
            modes.update({e["path"]: str(e.get("mode") or "") for e in entries if isinstance(e, dict) and e.get("type") == "blob"})
            if len(entries) < 100:
                break
        return modes

    def _read(self, target: ChangeTarget, sha: str, path: str) -> str | None:
        return read_text(self._call(target, "GET", f"/repository/files/{quote(path, safe='')}/raw", params={"ref": sha}))

    def branch_exists(self, target: ChangeTarget, branch: str) -> bool:
        if lookup.demo_mode():
            return demo.find(target, branch) is not None
        response = self._call(target, "GET", f"/repository/branches/{quote(branch, safe='')}")
        found = response.status_code == 200
        response.close()
        return found

    def find_fix_pull_request(self, target: ChangeTarget, branch: str) -> PullRequestLink | None:
        if lookup.demo_mode():
            return demo.find(target, branch)
        response = self._call(target, "GET", "/merge_requests", params={"source_branch": branch, "state": "opened"})
        if response.status_code != 200:
            response.close()
            return None
        found = self._json(response)
        return PullRequestLink(int(found[0]["iid"]), str(found[0]["web_url"]), created=False) if found else None

    def create_branch(self, target: ChangeTarget, branch: str, from_sha: str) -> None:
        if lookup.demo_mode():
            return
        response = self._call(target, "POST", "/repository/branches", json={"branch": branch, "ref": from_sha})
        expect(self.label, response, (201,), "create the branch").close()

    def commit_files(self, target: ChangeTarget, branch: str, parent_sha: str, files, message: str) -> str:
        if lookup.demo_mode():
            return demo.DEMO_SHA
        body = {"branch": branch, "commit_message": message, "last_commit_id": parent_sha, "actions": [_action(f) for f in files]}
        made = expect(self.label, self._call(target, "POST", "/repository/commits", json=body), (201,), "write the commit")
        return str(self._json(made).get("id") or "")

    def delete_branch(self, target: ChangeTarget, branch: str) -> None:
        if lookup.demo_mode():
            return
        try:
            self._call(target, "DELETE", f"/repository/branches/{quote(branch, safe='')}").close()
        except SourceLookupError as e:
            logger.warning("Could not remove the unused branch %s: %s", branch, e.code)

    def create_pull_request(self, target: ChangeTarget, branch: str, title: str, body: str) -> PullRequestLink:
        if lookup.demo_mode():
            return demo.open_request(target, branch, self.pull_request_url)
        payload = {"source_branch": branch, "target_branch": target.branch, "title": title, "description": body,
                   "remove_source_branch": True}
        response = self._call(target, "POST", "/merge_requests", json=payload)
        if response.status_code == 409:
            response.close()
            existing = self.find_fix_pull_request(target, branch)
            if existing is not None:
                return existing
            raise refused_write(self.label, 409, "open the merge request")
        made = self._json(expect(self.label, response, (201,), "open the merge request"))
        return PullRequestLink(int(made["iid"]), str(made["web_url"]))


def _action(file) -> dict:
    executable = file.mode == MODE_EXEC
    if file.content is None:
        return {"action": "chmod", "file_path": file.path, "execute_filemode": executable}
    return {"action": "create" if file.is_new else "update", "file_path": file.path, "content": file.content,
            "execute_filemode": executable}
