"""Fake GitLab and Bitbucket Cloud over real HTTP on 127.0.0.1. Response shapes follow the providers'
REST docs (docs/SOURCE_PROVIDERS.md lists the pages). Every request is recorded so a test can assert
what Launchpad sent, including that a token never travels in a URL."""
import io
import json
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

SHA = "a" * 40
OTHER_SHA = "b" * 40
GITLAB_TOKEN = "glpat-fake-good-token"
BITBUCKET_TOKEN = "bbat-fake-good-token"
DOCKERFILE = "FROM python:3.12-slim\nEXPOSE 3000\nCMD [\"python\", \"-m\", \"http.server\", \"3000\"]\n"


def archive_bytes(top_dir: str, files: dict[str, str] | None = None) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, text in (files or {"Dockerfile": DOCKERFILE}).items():
            data = text.encode()
            info = tarfile.TarInfo(name=f"{top_dir}/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class FakeServer:
    """Base: a threaded HTTP server whose handler calls `self.respond(method, path, query, headers, body)`."""

    def __init__(self):
        self.requests: list[dict] = []
        self.hooks: dict[str, dict] = {}
        self.scopes = ["read_api", "read_repository"]
        self.big_archive_bytes: int | None = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def _serve(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                parts = urlsplit(self.path)
                record = {"method": self.command, "path": unquote(parts.path), "query": parse_qs(parts.query),
                          "headers": {k.lower(): v for k, v in self.headers.items()}, "raw_path": parts.path,
                          "body": body}
                outer.requests.append(record)
                status, payload, extra = outer.respond(record)
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Content-Type", "application/octet-stream" if isinstance(payload, bytes) else "application/json")
                for key, value in (extra or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _serve

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def calls(self, method: str, path_prefix: str) -> list[dict]:
        return [r for r in self.requests if r["method"] == method and r["path"].startswith(path_prefix)]

    def respond(self, request):
        raise NotImplementedError


class FakeGitLab(FakeServer):
    def authorized(self, request) -> bool:
        return request["headers"].get("authorization") == f"Bearer {GITLAB_TOKEN}"

    def respond(self, request):
        path, method = request["raw_path"], request["method"]
        if not path.startswith("/api/v4/"):
            return 404, {"message": "404 Not Found"}, None
        route = path[len("/api/v4"):]
        if route.endswith("/repository/archive.tar.gz") and request["headers"].get("authorization") not in (None, f"Bearer {GITLAB_TOKEN}"):
            return 401, {"message": "401 Unauthorized"}, None
        if not self.authorized(request) and not route.endswith("/archive.tar.gz"):
            return 401, {"message": "401 Unauthorized"}, None
        if route == "/user":
            return 200, {"id": 1, "username": "alice", "name": "Alice"}, None
        if route == "/personal_access_tokens/self":
            return 200, {"id": 9, "name": "launchpad", "scopes": self.scopes, "active": True}, None
        if route == "/projects":
            return 200, [{
                "id": 42, "path_with_namespace": "acme/shop", "web_url": f"{self.base}/acme/shop",
                "default_branch": "main", "visibility": "private", "description": "Shop",
                "last_activity_at": "2026-12-01T10:00:00.000Z",
            }, {
                "id": 43, "path_with_namespace": "acme/tools/cli", "web_url": f"{self.base}/acme/tools/cli",
                "default_branch": "trunk", "visibility": "public", "description": None,
                "last_activity_at": "2026-11-01T10:00:00.000Z",
            }], None
        if route == "/projects/acme%2Fshop":
            return 200, {"id": 42, "path_with_namespace": "acme/shop", "default_branch": "main"}, None
        if route == "/projects/acme%2Fshop/repository/tree":
            if request["query"].get("ref") == ["nope"]:
                return 404, {"message": "404 Tree Not Found"}, None
            return 200, [
                {"id": "1", "name": "Dockerfile", "type": "blob", "path": "Dockerfile", "mode": "100644"},
                {"id": "2", "name": "api", "type": "tree", "path": "api", "mode": "040000"},
                {"id": "3", "name": "Dockerfile", "type": "blob", "path": "api/Dockerfile", "mode": "100644"},
            ], None
        if route == "/projects/acme%2Fshop/repository/files/Dockerfile/raw":
            return 200, DOCKERFILE.encode(), None
        if route == "/projects/acme%2Fshop/repository/commits/main":
            return 200, {"id": SHA, "short_id": SHA[:8], "title": "Ship it"}, None
        if route.startswith("/projects/acme%2Fshop/repository/commits/"):
            return 404, {"message": "404 Commit Not Found"}, None
        if route == "/projects/acme%2Fshop/repository/archive.tar.gz":
            if self.big_archive_bytes:
                return 200, b"x" * self.big_archive_bytes, None
            return 200, archive_bytes(f"shop-{request['query']['sha'][0]}-{request['query']['sha'][0]}"), None
        if route == "/projects/acme%2Fshop/merge_requests/5/notes" and method == "POST":
            return 201, {"id": 301, "body": json.loads(request["body"])["body"], "system": False}, None
        if route == "/projects/acme%2Fshop/hooks" and method == "POST":
            body = json.loads(request["body"])
            self.hooks["77"] = body
            return 201, {"id": 77, **{k: v for k, v in body.items() if k != "token"}}, None
        if route == "/projects/acme%2Fshop/hooks/77" and method == "DELETE":
            self.hooks.pop("77", None)
            return 200, {"id": 77}, None
        return 404, {"message": "404 Not Found"}, None


class FakeBitbucket(FakeServer):
    API = "/2.0"

    @property
    def api_base(self) -> str:
        return f"{self.base}{self.API}"

    def authorized(self, request) -> bool:
        return request["headers"].get("authorization") == f"Bearer {BITBUCKET_TOKEN}"

    def respond(self, request):
        path, method = request["path"], request["method"]
        if path.endswith(".tar.gz") and "/get/" in path:
            if not self.authorized(request):
                return 403, {"error": "forbidden"}, None
            sha = path.rsplit("/", 1)[-1][: -len(".tar.gz")]
            if self.big_archive_bytes:
                return 200, b"x" * self.big_archive_bytes, None
            return 200, archive_bytes(f"acme-shop-{sha[:12]}"), None
        if not path.startswith(self.API + "/"):
            return 404, {"error": {"message": "Not found"}}, None
        if not self.authorized(request):
            return 401, {"type": "error", "error": {"message": "Bad credentials"}}, None
        route = path[len(self.API):]
        if route == "/user":
            return 200, {"nickname": "alice", "display_name": "Alice", "uuid": "{u}"}, None
        if route == "/repositories":
            return 200, {"pagelen": 100, "values": [{
                "full_name": "acme/shop", "is_private": True, "description": "Shop",
                "updated_on": "2026-12-01T10:00:00.000000+00:00", "mainbranch": {"name": "main"},
                "links": {"html": {"href": "https://bitbucket.org/acme/shop"}},
            }]}, None
        if route == "/repositories/acme/shop":
            return 200, {"full_name": "acme/shop", "mainbranch": {"name": "main"}}, None
        if route == "/repositories/acme/shop/src/main/":
            return 200, {"pagelen": 100, "values": [
                {"path": "Dockerfile", "type": "commit_file"},
                {"path": "api", "type": "commit_directory"},
                {"path": "api/Dockerfile", "type": "commit_file"},
            ]}, None
        if route == "/repositories/acme/shop/src/main/Dockerfile":
            return 200, DOCKERFILE.encode(), None
        if route.startswith("/repositories/acme/shop/src/"):
            return 404, {"error": {"message": "No such commit"}}, None
        if route == "/repositories/acme/shop/refs/branches/main":
            return 200, {"name": "main", "target": {"hash": SHA}}, None
        if route.startswith("/repositories/acme/shop/refs/branches/"):
            return 404, {"error": {"message": "Branch not found"}}, None
        if route == "/repositories/acme/shop/pullrequests/3/comments" and method == "POST":
            return 201, {"type": "pullrequest_comment", "id": 401, "content": json.loads(request["body"])["content"]}, None
        if route == "/repositories/acme/shop/hooks" and method == "POST":
            body = json.loads(request["body"])
            self.hooks["{hook-1}"] = body
            return 201, {"uuid": "{hook-1}", "url": body["url"], "active": True}, None
        if route == "/repositories/acme/shop/hooks/{hook-1}" and method == "DELETE":
            self.hooks.pop("{hook-1}", None)
            return 204, b"", None
        return 404, {"error": {"message": "Not found"}}, None
