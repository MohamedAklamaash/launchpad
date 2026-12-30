"""Fake GitHub, GitLab and Bitbucket Cloud with a small in-memory git behind them: branches, commits with
file modes, pull (merge) requests. Enough of each REST API for Launchpad's fix pull request flow, over
real HTTP on 127.0.0.1. Every request is recorded (api/tests/source_fakes.py), so a test can assert what
was sent: that no force was used, the default branch was never written, no author was named."""
import base64
import hashlib
import json
from urllib.parse import parse_qs, quote, unquote

from api.tests.source_fakes import BITBUCKET_TOKEN, GITLAB_TOKEN, FakeServer

GITHUB_TOKEN = "gho_fake_good_token"
PLAIN, EXEC = "100644", "100755"


class FakeGit(FakeServer):
    """Repository acme/shop: `commits` maps an id to {path: (mode, text)}, `branches` a name to its head."""

    def __init__(self, files: dict[str, str] | None = None, modes: dict[str, str] | None = None):
        super().__init__()
        start = {p: ((modes or {}).get(p, PLAIN), t) for p, t in (files or {"app.py": "x\n"}).items()}
        self.commits = {self._id("root"): start}
        self.branches = {"main": next(iter(self.commits))}
        self.prs: list[dict] = []
        self.archived, self.can_push, self.private = False, True, True
        self.reject_branch_status: int | None = None
        self.reject_commit_status: int | None = None

    @staticmethod
    def _id(seed) -> str:
        return hashlib.sha1(str(seed).encode()).hexdigest()

    @property
    def head(self) -> str:
        return self.branches["main"]

    def files_at(self, ref: str) -> dict:
        return self.commits[self.branches.get(ref, ref)]

    def commit(self, branch: str, changes: dict[str, tuple[str, str | None]]) -> str:
        files = dict(self.files_at(branch))
        for path, (mode, text) in changes.items():
            files[path] = (mode, files[path][1] if text is None else text)
        new = self._id(f"{branch}{len(self.commits)}")
        self.commits[new] = files
        self.branches[branch] = new
        return new

    def written(self, branch: str = "main") -> list[dict]:
        """Requests that wrote to `branch`, by the paths each provider uses for a write."""
        return [r for r in self.requests if r["method"] in ("POST", "PATCH", "PUT", "DELETE") and branch in r["raw_path"]]

    def open_pr(self, number_key: str, **fields) -> dict:
        pr = {number_key: len(self.prs) + 1, **fields}
        self.prs.append(pr)
        return pr


class FakeGitHub(FakeGit):
    scopes_header: str | None = "repo, read:org"

    def respond(self, request):
        method, path, query = request["method"], request["path"], request["query"]
        if request["headers"].get("authorization") != f"Bearer {GITHUB_TOKEN}":
            return 401, {"message": "Bad credentials"}, None
        body = json.loads(request["body"]) if request["body"] else {}
        if path == "/user":
            return 200, {"login": "alice"}, ({"X-OAuth-Scopes": self.scopes_header} if self.scopes_header is not None else None)
        prefix = "/repos/acme/shop"
        if not path.startswith(prefix):
            return 404, {"message": "Not Found"}, None
        return self._repo(method, path[len(prefix):], query, body)

    def _repo(self, method, route, query, body):
        if route == "":
            return 200, {"private": self.private, "archived": self.archived, "default_branch": "main",
                         "permissions": {"push": self.can_push}}, None
        if route.startswith("/branches/"):
            name = route[len("/branches/"):]
            return (200, {"commit": {"sha": self.branches[name]}}, None) if name in self.branches else (404, {}, None)
        if route.startswith("/git/trees/") and method == "GET":
            files = self.commits[route.rsplit("/", 1)[-1]]
            return 200, {"tree": [{"path": p, "mode": m, "type": "blob", "sha": self._id(t)} for p, (m, t) in files.items()]}, None
        if route.startswith("/contents/"):
            files = self.commits[query["ref"][0]]
            mode_text = files.get(route[len("/contents/"):])
            if mode_text is None:
                return 404, {}, None
            text = mode_text[1]
            return 200, {"content": base64.b64encode(text.encode()).decode(), "size": len(text), "sha": self._id(text)}, None
        return self._git(method, route, query, body)

    def _git(self, method, route, query, body):
        if route.startswith("/git/ref/heads/"):
            return (200, {}, None) if route[len("/git/ref/heads/"):] in self.branches else (404, {}, None)
        if route == "/git/refs" and method == "POST":
            if self.reject_branch_status:
                return self.reject_branch_status, {"message": "Protected"}, None
            name = body["ref"].removeprefix("refs/heads/")
            if name in self.branches:
                return 422, {"message": "Reference already exists"}, None
            self.branches[name] = body["sha"]
            return 201, {"ref": body["ref"]}, None
        if route.startswith("/git/commits/"):
            return 200, {"tree": {"sha": route.rsplit("/", 1)[-1]}}, None
        if route == "/git/trees":
            if self.reject_commit_status:
                return self.reject_commit_status, {"message": "refused"}, None
            self.pending_tree = {e["path"]: (e["mode"], e.get("content")) for e in body["tree"]}
            self.pending_base = body["base_tree"]
            return 201, {"sha": self._id(("tree", len(self.requests)))}, None
        if route == "/git/commits":
            parent = body["parents"][0]
            files = dict(self.commits[parent])
            for path, (mode, text) in self.pending_tree.items():
                files[path] = (mode, files[path][1] if text is None else text)
            new = self._id(("commit", len(self.commits)))
            self.commits[new] = files
            return 201, {"sha": new}, None
        if route.startswith("/git/refs/heads/"):
            return self._ref(method, route[len("/git/refs/heads/"):], body)
        if route == "/pulls" and method == "GET":
            head = query["head"][0].split(":", 1)[1]
            return 200, [{"number": p["number"], "html_url": p["html_url"]} for p in self.prs if p["head"] == head], None
        if route == "/pulls" and method == "POST":
            if any(p["head"] == body["head"] for p in self.prs):
                return 422, {"message": "A pull request already exists"}, None
            number = len(self.prs) + 1
            pr = self.open_pr("number", head=body["head"], base=body["base"], title=body["title"], body=body["body"],
                              html_url=f"https://github.com/acme/shop/pull/{number}")
            return 201, pr, None
        return 404, {}, None

    def _ref(self, method, name, body):
        if method == "DELETE":
            self.branches.pop(name, None)
            return 204, b"", None
        if body.get("force"):
            return 422, {"message": "forced"}, None
        self.branches[name] = body["sha"]
        return 200, {"object": {"sha": body["sha"]}}, None


class FakeGitLabRepo(FakeGit):
    access_level = 40

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.token_scopes = ["api"]

    def respond(self, request):
        method, route, query = request["method"], request["raw_path"].removeprefix("/api/v4"), request["query"]
        if request["headers"].get("authorization") != f"Bearer {GITLAB_TOKEN}":
            return 401, {"message": "401 Unauthorized"}, None
        body = json.loads(request["body"]) if request["body"] else {}
        if route == "/user":
            return 200, {"username": "alice"}, None
        if route == "/personal_access_tokens/self":
            return 200, {"scopes": self.token_scopes}, None
        prefix = "/projects/acme%2Fshop"
        if not route.startswith(prefix):
            return 404, {}, None
        return self._project(method, route[len(prefix):], query, body)

    def _project(self, method, route, query, body):
        if route == "":
            return 200, {"default_branch": "main", "archived": self.archived,
                         "permissions": {"project_access": {"access_level": self.access_level}, "group_access": None}}, None
        if route.startswith("/repository/commits/") and method == "GET":
            name = unquote(route.rsplit("/", 1)[-1])
            return (200, {"id": self.branches[name]}, None) if name in self.branches else (404, {}, None)
        if route == "/repository/tree":
            files = self.commits[query["ref"][0]]
            return 200, [{"path": p, "type": "blob", "mode": m} for p, (m, _) in files.items()], None
        if route.startswith("/repository/files/"):
            files = self.commits[query["ref"][0]]
            entry = files.get(unquote(route.split("/")[3]))
            return (200, entry[1].encode(), None) if entry else (404, {}, None)
        if route.startswith("/repository/branches"):
            return self._branch(method, route, body)
        if route == "/repository/commits" and method == "POST":
            return self._commit(body)
        if route == "/merge_requests":
            return self._merge_requests(method, query, body)
        return 404, {}, None

    def _branch(self, method, route, body):
        name = unquote(route.rsplit("/", 1)[-1])
        if method == "POST":
            if self.reject_branch_status:
                return self.reject_branch_status, {"message": "Protected"}, None
            self.branches[body["branch"]] = body["ref"]
            return 201, {"name": body["branch"]}, None
        if method == "DELETE":
            self.branches.pop(name, None)
            return 204, b"", None
        return (200, {"name": name}, None) if name in self.branches else (404, {}, None)

    def _commit(self, body):
        if self.reject_commit_status:
            return self.reject_commit_status, {"message": "refused"}, None
        if self.branches.get(body["branch"]) != body["last_commit_id"]:
            return 400, {"message": "branch changed"}, None
        changes = {}
        for action in body["actions"]:
            mode = EXEC if action["execute_filemode"] else PLAIN
            changes[action["file_path"]] = (mode, action.get("content"))
        return 201, {"id": self.commit(body["branch"], changes)}, None

    def _merge_requests(self, method, query, body):
        if method == "GET":
            opened = [p for p in self.prs if p["source_branch"] == query["source_branch"][0]]
            return 200, [{"iid": p["iid"], "web_url": p["web_url"]} for p in opened], None
        if any(p["source_branch"] == body["source_branch"] for p in self.prs):
            return 409, {"message": "Another open merge request already exists"}, None
        number = len(self.prs) + 1
        return 201, self.open_pr("iid", source_branch=body["source_branch"], target_branch=body["target_branch"],
                                 title=body["title"], description=body["description"],
                                 web_url=f"{self.base}/acme/shop/-/merge_requests/{number}"), None


class FakeBitbucketRepo(FakeGit):
    API = "/2.0"
    scopes_header: str | None = "repository:write, pullrequest:write"

    @property
    def api_base(self) -> str:
        return f"{self.base}{self.API}"

    def respond(self, request):
        method, route, query = request["method"], request["path"].removeprefix(self.API), request["query"]
        if request["headers"].get("authorization") != f"Bearer {BITBUCKET_TOKEN}":
            return 401, {"error": {"message": "Bad credentials"}}, None
        if route == "/user":
            return 200, {"nickname": "alice"}, ({"X-OAuth-Scopes": self.scopes_header} if self.scopes_header is not None else None)
        prefix = "/repositories/acme/shop"
        if not route.startswith(prefix):
            return 404, {}, None
        return self._repo(method, route[len(prefix):], query, request["body"])

    def _repo(self, method, route, query, raw):
        if route == "":
            return 200, {"full_name": "acme/shop", "mainbranch": {"name": "main"}}, None
        if route.startswith("/refs/branches"):
            return self._branch(method, route, raw)
        if route == "/src" and method == "POST":
            return self._commit(parse_qs(raw.decode(), keep_blank_values=True))
        if route.startswith("/src/"):
            ref, _, path = route[len("/src/"):].partition("/")
            files = self.commits[ref]
            if path == "":
                return 200, {"values": [{"path": p, "type": "commit_file"} for p in files]}, None
            return (200, files[path][1].encode(), None) if path in files else (404, {}, None)
        if route == "/pullrequests":
            return self._pull_requests(method, query, raw)
        return 404, {}, None

    def _branch(self, method, route, raw):
        if method == "POST":
            if self.reject_branch_status:
                return self.reject_branch_status, {"error": {"message": "Protected"}}, None
            body = json.loads(raw)
            self.branches[body["name"]] = body["target"]["hash"]
            return 201, {"name": body["name"]}, None
        name = unquote(route[len("/refs/branches/"):])
        if method == "DELETE":
            self.branches.pop(name, None)
            return 204, b"", None
        return (200, {"name": name, "target": {"hash": self.branches[name]}}, None) if name in self.branches else (404, {}, None)

    def _commit(self, form):
        if self.reject_commit_status:
            return self.reject_commit_status, {"error": {"message": "refused"}}, None
        branch, parent = form["branch"][0], form["parents"][0]
        if self.branches.get(branch) != parent:
            return 400, {"error": {"message": "parent is not the branch head"}}, None
        reserved = {"message", "branch", "parents"}
        new = self.commit(branch, {p: (PLAIN, v[0]) for p, v in form.items() if p not in reserved})
        return 201, b"", {"Location": f"{self.api_base}/repositories/acme/shop/commit/{quote(new)}"}

    def _pull_requests(self, method, query, raw):
        if method == "GET":
            wanted = query["q"][0].split('"')[1]
            return 200, {"values": [{"id": p["id"], "links": {"html": {"href": p["href"]}}} for p in self.prs
                                    if p["source"] == wanted]}, None
        body = json.loads(raw)
        source = body["source"]["branch"]["name"]
        if any(p["source"] == source for p in self.prs):
            return 400, {"error": {"message": "There is already an open pull request"}}, None
        number = len(self.prs) + 1
        pr = self.open_pr("id", source=source, destination=body["destination"]["branch"]["name"], title=body["title"],
                          description=body["description"], href=f"https://bitbucket.org/acme/shop/pull-requests/{number}")
        return 201, {"id": pr["id"], "links": {"html": {"href": pr["href"]}}}, None
