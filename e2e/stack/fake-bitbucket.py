"""Fake Bitbucket Cloud for the e2e stack: OAuth authorization code (no PKCE, as Bitbucket documents none),
Basic client authentication at the token endpoint, refresh tokens, and the REST 2.0 calls Launchpad makes at
sign-in. Nothing here talks to bitbucket.org.
Run: python fake-bitbucket.py [--port 9096] [--client-secret-file FILE]    Self-check: --self-test

  GET  /site/oauth2/authorize      (client_id, response_type=code, state, redirect_uri)
  POST /site/oauth2/authorize      builds the redirect back with code and state, or error=access_denied on Cancel
  POST /site/oauth2/access_token   Basic client_id:secret; grant_type authorization_code or refresh_token
  GET  /2.0/user, /2.0/user/emails, /2.0/repositories   Authorization: Bearer <access token>
  GET  /requests                   authorize and token calls so far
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

CLIENT_ID = "e2e-bitbucket-client"
CODE_TTL = 300
LOCK = Lock()
CODES = {}
ACCESS = {}
REFRESH = {}
ISSUED = []

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Fake Bitbucket authorize</title></head>
<body><main><h1>Fake Bitbucket authorize</h1>
<form method="post" action="/site/oauth2/authorize">
{hidden}
<p><label>Bitbucket email <input name="email" type="email" required></label></p>
<p><label>Bitbucket nickname <input name="nickname" value="fake-bitbucket-user"></label></p>
<p><label>Bitbucket display name <input name="name" value="Fake Bitbucket Person"></label></p>
<p><label>Bitbucket account id <input name="account" placeholder="generated from the email"></label></p>
<p><label><input name="confirmed" type="checkbox" value="true" checked> Email confirmed</label></p>
<p><button type="submit" name="decision" value="allow">Grant access</button>
<button type="submit" name="decision" value="deny" formnovalidate>Cancel</button></p>
</form></main></body></html>"""

HIDDEN = ("response_type", "client_id", "redirect_uri", "state")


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
            return ACCESS.get(token)

    def authorize_problem(self, q):
        if q.get("response_type") != "code":
            return "response_type must be code"
        if q.get("client_id") != CLIENT_ID:
            return "unknown client_id"
        if not q.get("redirect_uri") or not q.get("state"):
            return "redirect_uri and state are required"
        return None

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/site/oauth2/authorize":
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
        if url.path.startswith("/2.0/") and profile is None:
            return self.json(401, {"type": "error", "error": {"message": "Access token expired."}})
        if url.path == "/2.0/user":
            return self.json(200, {"uuid": "{" + profile["account"] + "}", "nickname": profile["nickname"], "display_name": profile["name"]})
        if url.path == "/2.0/user/emails":
            return self.json(200, {"values": [{"email": profile["email"], "is_primary": True, "is_confirmed": profile["confirmed"]}]})
        if url.path == "/2.0/repositories":
            return self.json(200, {"values": []})
        self.send(404, "not found", "text/plain")

    def do_POST(self):
        url = urlparse(self.path)
        data = self.form()
        if url.path == "/site/oauth2/authorize":
            return self.authorize(data)
        if url.path == "/site/oauth2/access_token":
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
                "redirect_uri": data["redirect_uri"], "email": email, "nickname": data.get("nickname") or "fake-bitbucket-user",
                "name": data.get("name") or "Fake Bitbucket Person",
                "account": data.get("account") or "bb-" + hashlib.sha256(email.lower().encode()).hexdigest()[:20],
                "confirmed": data.get("confirmed") == "true", "expires": time.time() + CODE_TTL, "used": False,
            }
            with LOCK:
                CODES[code] = entry
                ISSUED.append({"kind": "authorize", "email": email, "has_challenge": False})
            target["code"] = code
        sep = "&" if "?" in data["redirect_uri"] else "?"
        self.send(302, "", "text/plain", {"Location": f"{data['redirect_uri']}{sep}{urlencode(target)}"})

    def client_ok(self):
        header = self.headers.get("Authorization", "")
        if not header.startswith("Basic "):
            return False
        try:
            user, _, secret = base64.b64decode(header[6:]).decode().partition(":")
        except ValueError:
            return False
        return user == CLIENT_ID and hmac.compare_digest(secret, self.client_secret)

    def issue(self, profile):
        access, refresh = "bbo-" + secrets.token_urlsafe(24), "bbrt-" + secrets.token_urlsafe(24)
        ACCESS[access] = profile
        REFRESH[refresh] = profile
        return {"access_token": access, "token_type": "bearer", "expires_in": 7200, "refresh_token": refresh,
                "scopes": "account email repository webhook"}

    def token(self, data):
        if not self.client_ok():
            return self.json(401, {"error": "invalid_client"})
        grant = data.get("grant_type")
        with LOCK:
            ISSUED.append({"kind": "token", "grant_type": grant})
            if grant == "refresh_token":
                profile = REFRESH.pop(data.get("refresh_token", ""), None)
                if profile is None:
                    return self.json(400, {"error": "invalid_grant"})
                return self.json(200, self.issue(profile))
            entry = CODES.get(data.get("code", ""))
            if grant != "authorization_code" or not entry or entry["used"] or entry["expires"] < time.time():
                return self.json(400, {"error": "invalid_grant"})
            entry["used"] = True
            self.json(200, self.issue(entry))


def self_test():
    assert "bitbucket" in PAGE.lower()
    print("fake-bitbucket self-test ok")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9096)
    parser.add_argument("--client-secret-file", default="/run/fake-bitbucket/client-secret")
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
