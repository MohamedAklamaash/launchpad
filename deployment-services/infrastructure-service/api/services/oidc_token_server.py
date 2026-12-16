"""A loopback endpoint that hands one Terraform run fresh Launchpad OIDC tokens for one subject.

Minted tokens live TOKEN_TTL_SECONDS (5 minutes), but a Terraform apply can run for most of an
hour and its cloud provider exchanges a token whenever it needs a new access token. Instead of
minting a long-lived token, the worker serves fresh ones on 127.0.0.1 for the length of the run:

- azurerm reads ARM_OIDC_REQUEST_URL / ARM_OIDC_REQUEST_TOKEN (the GitHub Actions protocol);
- Google's external_account credential reads a `url` credential source.

Both send `Authorization: Bearer <run token>` and read the JWT from the `value` field. The run
token is random per run and compared in constant time; the subject and audience are fixed when
the server starts, so a caller cannot ask for any other token. The server stops when the run ends.
"""
import hmac
import json
import secrets
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN_PATH = "/token"


@dataclass(frozen=True)
class TokenEndpoint:
    url: str
    bearer: str

    def __repr__(self) -> str:
        return f"TokenEndpoint(url={self.url!r})"


def _handler(subject: str, audience: str, bearer: str):
    from api.services import oidc_issuer

    expected = f"Bearer {bearer}".encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 (http.server naming)
            if self.path.split("?", 1)[0] != TOKEN_PATH:
                self._send(404, {"error": "not found"})
                return
            presented = (self.headers.get("Authorization") or "").encode()
            if not hmac.compare_digest(presented, expected):
                self._send(401, {"error": "unauthorized"})
                return
            try:
                minted = oidc_issuer.mint(subject, audience)
            except oidc_issuer.OidcIssuerError:
                self._send(503, {"error": "issuer unavailable"})
                return
            self._send(200, {"value": minted.token, "expires_at": minted.expires_at})

        def _send(self, status, body):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format, *args):  # noqa: A002 - never log requests (they carry the bearer)
            return

    return Handler


@contextmanager
def serve_tokens(subject: str, audience: str):
    """Yields a TokenEndpoint on 127.0.0.1 serving tokens for exactly this subject and audience."""
    if not subject or not audience:
        raise ValueError("a token endpoint needs a subject and an audience")
    bearer = secrets.token_urlsafe(32)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(subject, audience, bearer))
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="oidc-token-endpoint", daemon=True)
    thread.start()
    try:
        yield TokenEndpoint(url=f"http://127.0.0.1:{server.server_address[1]}{TOKEN_PATH}", bearer=bearer)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
