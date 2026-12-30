"""Fake GitHub for the e2e stack: the OAuth web flow and the three API calls auth-service makes.
Nothing here talks to github.com. Run: python fake-github.py [--port 9098] [--registered-callback URL]
Self-check: python fake-github.py --self-test

  GET  /login/oauth/authorize    (client_id, redirect_uri, scope, state) renders a form; the person (or spec) picks the account
  POST /login/oauth/authorize    redirects back with code and state, or error=access_denied on Cancel
  POST /login/oauth/access_token code exchange, answers {access_token, token_type, scope}
  GET  /user                     Bearer token -> {login, id, avatar_url, email}
  GET  /user/emails              Bearer token -> [{email, primary, verified, visibility}]
  GET  /requests                 authorizations so far, newest last (specs assert what the app sent)

Like GitHub, redirect_uri must sit at or below the registered callback's path, and the token exchange must
repeat the redirect_uri the authorization used.
"""
import argparse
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

CLIENT_ID = "e2e-github-client"
CODE_TTL = 300
LOCK = Lock()
CODES = {}
TOKENS = {}
ISSUED = []

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Fake GitHub authorize</title></head>
<body><main><h1>Fake GitHub authorize</h1>
<form method="post" action="/login/oauth/authorize">
{hidden}
<p><label>GitHub login <input name="login" required></label></p>
<p><label>GitHub id <input name="id" placeholder="generated from the login"></label></p>
<p><label>GitHub email <input name="email" type="email"></label></p>
<p><label><input name="email_verified" type="checkbox" value="true" checked> Email verified</label></p>
<p><button type="submit" name="decision" value="allow">Authorize</button>
<button type="submit" name="decision" value="deny" formnovalidate>Cancel</button></p>
</form></main></body></html>"""

HIDDEN = ("client_id", "redirect_uri", "state", "scope")


def numeric_id(login):
    return str(int.from_bytes(hashlib.sha256(login.lower().encode()).digest()[:6], "big") % 900_000_000 + 100_000_000)


def redirect_allowed(registered, redirect_uri):
    given, base = urlparse(redirect_uri), urlparse(registered)
    if (given.scheme, given.netloc) != (base.scheme, base.netloc):
        return False
    path = base.path.rstrip("/")
    return given.path == path or given.path.startswith(path + "/")


class Handler(BaseHTTPRequestHandler):
    client_secret = ""
    registered_callback = ""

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
        raw = self.rfile.read(length).decode()
        if "json" in (self.headers.get("Content-Type") or ""):
            return json.loads(raw or "{}")
        return {k: v[0] for k, v in parse_qs(raw, keep_blank_values=True).items()}

    def account(self):
        header = self.headers.get("Authorization", "")
        token = header.split(" ", 1)[1] if header.lower().startswith(("bearer ", "token ")) else ""
        with LOCK:
            return TOKENS.get(token)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/requests":
            with LOCK:
                return self.json(200, ISSUED)
        if url.path == "/login/oauth/authorize":
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            problem = self.authorize_problem(query)
            if problem:
                return self.send(400, problem, "text/plain")
            hidden = "".join(
                f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(query.get(k, ""))}">' for k in HIDDEN
            )
            return self.send(200, PAGE.format(hidden=hidden), "text/html; charset=utf-8")
        if url.path in ("/user", "/user/emails"):
            account = self.account()
            if not account:
                return self.json(401, {"message": "Bad credentials"})
            if url.path == "/user":
                return self.json(200, {
                    "login": account["login"], "id": int(account["id"]),
                    "avatar_url": "https://avatars.githubusercontent.com/u/583231?v=4", "email": account["public_email"],
                })
            return self.json(200, account["emails"])
        self.send(404, "not found", "text/plain")

    def authorize_problem(self, q):
        if q.get("client_id") != CLIENT_ID:
            return "unknown client_id"
        if not q.get("state") or not q.get("redirect_uri"):
            return "redirect_uri and state are required"
        if not redirect_allowed(self.registered_callback, q["redirect_uri"]):
            return "redirect_uri is not under the registered callback URL"
        return None

    def do_POST(self):
        url = urlparse(self.path)
        data = self.form()
        if url.path == "/login/oauth/authorize":
            return self.authorize(data)
        if url.path == "/login/oauth/access_token":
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
            login = data.get("login", "").strip()
            email = data.get("email", "").strip()
            verified = data.get("email_verified") == "true"
            code = secrets.token_urlsafe(24)
            account = {
                "login": login,
                "id": data.get("id") or numeric_id(login),
                "public_email": email or None,
                "emails": [{"email": email, "primary": True, "verified": verified, "visibility": "public"}] if email else [],
            }
            with LOCK:
                CODES[code] = {"redirect_uri": data["redirect_uri"], "account": account, "expires": time.time() + CODE_TTL, "used": False}
                ISSUED.append({"login": login, "id": account["id"], "email": email, "verified": verified,
                               "redirect_uri": data["redirect_uri"], "scope": data.get("scope", "")})
            target["code"] = code
        sep = "&" if "?" in data["redirect_uri"] else "?"
        self.send(302, "", "text/plain", {"Location": f"{data['redirect_uri']}{sep}{urlencode(target)}"})

    def token(self, data):
        if data.get("client_id") != CLIENT_ID or not hmac.compare_digest(data.get("client_secret", ""), self.client_secret):
            return self.json(200, {"error": "incorrect_client_credentials"})
        with LOCK:
            entry = CODES.get(data.get("code", ""))
            if not entry or entry["used"] or entry["expires"] < time.time():
                return self.json(200, {"error": "bad_verification_code"})
            entry["used"] = True
            if data.get("redirect_uri") and data["redirect_uri"] != entry["redirect_uri"]:
                return self.json(200, {"error": "redirect_uri_mismatch"})
            token = "gho_" + secrets.token_urlsafe(24)
            TOKENS[token] = entry["account"]
        self.json(200, {"access_token": token, "token_type": "bearer", "scope": "repo,read:org,user:email"})


def self_test():
    registered = "https://app.example/api/user/callback"
    assert redirect_allowed(registered, registered)
    assert redirect_allowed(registered, registered + "/link")
    assert not redirect_allowed(registered, "https://app.example/api/user/callbackx")
    assert not redirect_allowed(registered, "https://evil.example/api/user/callback")
    assert not redirect_allowed(registered, "https://app.example/other")
    assert numeric_id("octo") == numeric_id("OCTO") and numeric_id("octo") != numeric_id("cat")
    print("fake-github self-test ok")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9098)
    parser.add_argument("--registered-callback", default="https://launchpad.home.arpa/api/user/callback")
    parser.add_argument("--client-secret-file", default="/run/fake-github/client-secret")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    with open(args.client_secret_file, encoding="utf-8") as f:
        Handler.client_secret = f.read().strip()
    if not Handler.client_secret:
        sys.exit("client secret file is empty")
    Handler.registered_callback = args.registered_callback
    ThreadingHTTPServer(("0.0.0.0", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
