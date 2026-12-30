"""Fake GitLab for the e2e stack: OAuth authorization code with PKCE (S256), rotating single-use refresh
tokens, and the few REST v4 calls Launchpad makes at sign-in. Nothing here talks to gitlab.com.
Run: python fake-gitlab.py [--port 9097] [--client-secret-file FILE]    Self-check: --self-test

  GET  /oauth/authorize   (client_id, redirect_uri, response_type=code, scope, state, code_challenge, code_challenge_method)
  POST /oauth/authorize   builds the redirect back with code and state, or error=access_denied on Cancel
  POST /oauth/token       grant_type authorization_code (client_secret, code_verifier) or refresh_token
  GET  /api/v4/user, /api/v4/user/emails, /api/v4/projects   Authorization: Bearer <access token>
  GET  /requests          authorize and token calls so far (specs assert what the app sent)
  POST /expire            {"all": true} makes every access token answer 401 and every refresh token fail
"""
import argparse
import base64
import hashlib
import hmac
import html
import json
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from urllib.parse import parse_qs, urlencode, urlparse

CLIENT_ID = "e2e-gitlab-client"
CODE_TTL = 300
LOCK = Lock()
CODES = {}
ACCESS = {}
REFRESH = {}
ISSUED = []
STATE = {"expired": False}

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Fake GitLab authorize</title></head>
<body><main><h1>Fake GitLab authorize</h1>
<form method="post" action="/oauth/authorize">
{hidden}
<p><label>GitLab email <input name="email" type="email" required></label></p>
<p><label>GitLab username <input name="username" value="fake-gitlab-user"></label></p>
<p><label>GitLab name <input name="name" value="Fake GitLab Person"></label></p>
<p><label>GitLab user id <input name="user_id" placeholder="generated from the email"></label></p>
<p><label><input name="confirmed" type="checkbox" value="true" checked> Email confirmed</label></p>
<p><button type="submit" name="decision" value="allow">Authorize</button>
<button type="submit" name="decision" value="deny" formnovalidate>Cancel</button></p>
</form></main></body></html>"""

HIDDEN = ("response_type", "client_id", "redirect_uri", "state", "code_challenge", "code_challenge_method", "scope")


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def pkce_matches(verifier, challenge):
    return hmac.compare_digest(b64(hashlib.sha256(verifier.encode()).digest()), challenge)


class Handler(BaseHTTPRequestHandler):
    client_secret = ""

    def log_message(self, *args):
        pass

    def send(self, status, body, ctype="application/json", headers=None):
        raw = body if isinstance(body, bytes) else body.encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def json(self, status, payload):
        self.send(status, json.dumps(payload))

    def form(self):
        length = int(self.headers.get("Content-Length") or 0)
        return {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode(), keep_blank_values=True).items()}

    def profile(self):
        token = self.headers.get("Authorization", "").removeprefix("Bearer ")
        with LOCK:
            return None if STATE["expired"] else ACCESS.get(token)

    def authorize_problem(self, q):
        if q.get("response_type") != "code":
            return "response_type must be code"
        if q.get("client_id") != CLIENT_ID:
            return "unknown client_id"
        if not q.get("redirect_uri") or not q.get("state"):
            return "redirect_uri and state are required"
        if q.get("code_challenge_method") != "S256" or not q.get("code_challenge"):
            return "PKCE S256 is required"
        return None

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/oauth/authorize":
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            problem = self.authorize_problem(query)
            if problem:
                return self.send(400, problem, "text/plain")
            hidden = "".join(f'<input type="hidden" name="{k}" value="{html.escape(query.get(k, ""))}">' for k in HIDDEN)
            return self.send(200, PAGE.format(hidden=hidden), "text/html; charset=utf-8")
        if url.path == "/requests":
            with LOCK:
                return self.json(200, ISSUED)
        profile = self.profile()
        if url.path.startswith("/api/v4/") and profile is None:
            return self.json(401, {"message": "401 Unauthorized"})
        if url.path == "/api/v4/user":
            return self.json(200, {
                "id": profile["id"], "username": profile["username"], "name": profile["name"], "email": profile["email"],
                "confirmed_at": "2024-01-01T00:00:00Z" if profile["confirmed"] else None,
            })
        if url.path == "/api/v4/user/emails":
            return self.json(200, [{"id": 1, "email": profile["email"], "confirmed_at": "2024-01-01T00:00:00Z" if profile["confirmed"] else None}])
        if url.path == "/api/v4/projects":
            return self.json(200, [])
        self.send(404, "not found", "text/plain")

    def do_POST(self):
        url = urlparse(self.path)
        if url.path == "/expire":
            with LOCK:
                STATE["expired"] = True
            return self.json(200, {"expired": True})
        data = self.form()
        if url.path == "/oauth/authorize":
            return self.authorize(data)
        if url.path == "/oauth/token":
            return self.token(data)
        self.send(404, "not found", "text/plain")

    def authorize(self, data):
        problem = self.authorize_problem(data)
        if problem:
            return self.send(400, problem, "text/plain")
        target = {"state": data["state"]}
        if data.get("decision") != "allow":
            target["error"] = "access_denied"
        else:
            email = data.get("email", "").strip()
            code = secrets.token_urlsafe(24)
            entry = {
                "client_id": data["client_id"], "redirect_uri": data["redirect_uri"], "challenge": data["code_challenge"],
                "email": email, "username": data.get("username") or "fake-gitlab-user",
                "name": data.get("name") or "Fake GitLab Person",
                "id": int(data["user_id"]) if data.get("user_id", "").isdigit() else int(hashlib.sha256(email.lower().encode()).hexdigest()[:8], 16),
                "confirmed": data.get("confirmed") == "true", "expires": time.time() + CODE_TTL, "used": False,
            }
            with LOCK:
                CODES[code] = entry
                ISSUED.append({"kind": "authorize", "email": email, "scope": data.get("scope", ""), "challenge_method": data.get("code_challenge_method")})
            target["code"] = code
        sep = "&" if "?" in data["redirect_uri"] else "?"
        self.send(302, "", "text/plain", {"Location": f"{data['redirect_uri']}{sep}{urlencode(target)}"})

    def issue(self, profile):
        access, refresh = "glo-" + secrets.token_urlsafe(24), "glrt-" + secrets.token_urlsafe(24)
        ACCESS[access] = profile
        REFRESH[refresh] = profile
        return {"access_token": access, "token_type": "Bearer", "expires_in": 7200, "refresh_token": refresh,
                "scope": "read_user api", "created_at": int(time.time())}

    def token(self, data):
        def refuse(error, status=400):
            self.json(status, {"error": error})

        if data.get("client_id") != CLIENT_ID:
            return refuse("invalid_client", 401)
        grant = data.get("grant_type")
        with LOCK:
            ISSUED.append({"kind": "token", "grant_type": grant, "has_secret": bool(data.get("client_secret")), "has_verifier": bool(data.get("code_verifier"))})
            if grant == "refresh_token":
                profile = REFRESH.pop(data.get("refresh_token", ""), None)
                if profile is None or STATE["expired"]:
                    return refuse("invalid_grant")
                return self.json(200, self.issue(profile))
            if grant != "authorization_code":
                return refuse("unsupported_grant_type")
            if not hmac.compare_digest(data.get("client_secret", ""), self.client_secret):
                return refuse("invalid_client", 401)
            entry = CODES.get(data.get("code", ""))
            if not entry or entry["used"] or entry["expires"] < time.time():
                return refuse("invalid_grant")
            entry["used"] = True
            if data.get("redirect_uri") != entry["redirect_uri"] or not pkce_matches(data.get("code_verifier", ""), entry["challenge"]):
                return refuse("invalid_grant")
            self.json(200, self.issue(entry))


def self_test():
    verifier = secrets.token_urlsafe(48)
    assert pkce_matches(verifier, b64(hashlib.sha256(verifier.encode()).digest()))
    assert not pkce_matches("other", b64(hashlib.sha256(verifier.encode()).digest()))
    print("fake-gitlab self-test ok")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9097)
    parser.add_argument("--client-secret-file", default="/run/fake-gitlab/client-secret")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    with open(args.client_secret_file, encoding="utf-8") as f:
        Handler.client_secret = f.read().strip()
    if not Handler.client_secret:
        sys.exit("client secret file is empty")
    ThreadingHTTPServer(("0.0.0.0", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
