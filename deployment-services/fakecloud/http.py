"""A small threaded JSON HTTP server with a regex router and a request log, shared by the fakes."""
import json
import re
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


@dataclass
class Request:
    method: str
    path: str
    query: dict
    headers: dict
    raw: bytes
    match: re.Match | None = None

    @property
    def json(self):
        if not self.raw:
            return None
        try:
            return json.loads(self.raw)
        except ValueError:
            return None

    @property
    def form(self) -> dict:
        return {k: v[-1] for k, v in parse_qs(self.raw.decode(errors="replace")).items()}

    @property
    def bearer(self) -> str | None:
        value = self.headers.get("authorization") or ""
        return value[7:] if value.lower().startswith("bearer ") else None

    def group(self, name):
        return self.match.group(name) if self.match else None


@dataclass
class Response:
    status: int = 200
    body: object = None
    headers: dict = field(default_factory=dict)
    text: str | None = None


def json_response(status, body=None, **headers) -> Response:
    return Response(status=status, body=body, headers=headers)


class FakeHttpServer:
    """Routes are (method or "*", compiled path regex, handler(request) -> Response | (status, body))."""

    def __init__(self):
        self.routes = []
        self.requests: list[Request] = []
        self._server = None
        self._thread = None
        self.lock = threading.RLock()

    def route(self, method, pattern):
        compiled = re.compile(pattern)

        def register(handler):
            self.routes.append((method, compiled, handler))
            return handler

        return register

    def dispatch(self, request: Request) -> Response:
        for method, pattern, handler in self.routes:
            if method not in ("*", request.method):
                continue
            match = pattern.fullmatch(request.path)
            if match is None:
                continue
            request.match = match
            with self.lock:
                result = handler(request)
            if isinstance(result, Response):
                return result
            status, body = result
            return Response(status=status, body=body)
        return Response(status=404, body={"error": {"code": 404, "status": "NOT_FOUND",
                                                    "message": f"{request.method} {request.path} is not served by this fake"}})

    @property
    def url(self) -> str:
        port = self._server.server_address[1]
        return f"http://127.0.0.1:{port}"

    def start(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                return

            def _serve(self):
                parts = urlsplit(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                request = Request(
                    method=self.command, path=parts.path,
                    query={k: v[-1] for k, v in parse_qs(parts.query, keep_blank_values=True).items()},
                    headers={k.lower(): v for k, v in self.headers.items()}, raw=raw,
                )
                outer.requests.append(request)
                try:
                    response = outer.dispatch(request)
                except Exception as exc:  # a bug in the fake must be visible, not a hang
                    response = Response(status=500, body={"error": {"code": 500, "message": f"fake crashed: {exc!r}"}})
                if response.text is not None:
                    data = response.text.encode()
                    content_type = "text/plain"
                elif response.body is None:
                    data = b""
                    content_type = "application/json"
                else:
                    data = json.dumps(response.body).encode()
                    content_type = "application/json"
                self.send_response(response.status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                for key, value in response.headers.items():
                    self.send_header(key, value)
                self.end_headers()
                if data:
                    self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _serve

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.url

    def stop(self):
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()

    def calls(self, method=None, path_contains=None) -> list[Request]:
        return [r for r in self.requests
                if (method is None or r.method == method) and (path_contains is None or path_contains in r.path)]


def verify_launchpad_token(token: str, *, jwks: dict, issuer: str, audience: str) -> dict:
    """Verify a token Launchpad's issuer signed the way a relying cloud would: signature against the
    published JWKS, exact issuer and audience, not expired. Returns the claims or raises jwt exceptions."""
    import jwt

    header = jwt.get_unverified_header(token)
    key = next((k for k in jwks.get("keys", []) if k.get("kid") == header.get("kid")), None)
    if key is None:
        raise jwt.InvalidTokenError("no key with that kid in the issuer's JWKS")
    public = jwt.PyJWK(key).key
    return jwt.decode(token, public, algorithms=["RS256"], audience=audience, issuer=issuer)
