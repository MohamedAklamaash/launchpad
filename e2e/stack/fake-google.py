"""Fake Google OIDC provider for the e2e stack. Authorization-code flow with PKCE (S256) and RS256 ID tokens.
Nothing here talks to Google. Run: python fake-google.py [--port 9099] [--issuer http://fake-google:9099]
Self-check: python fake-google.py --self-test

  GET  /.well-known/openid-configuration
  GET  /jwks
  GET  /authorize   (client_id, redirect_uri, response_type=code, scope, state, nonce, code_challenge, code_challenge_method)
                    renders a sign-in form; the person (or spec) picks the identity
  POST /authorize   builds the redirect back with code and state, or error=access_denied on Cancel
  POST /token       code exchange, answers {access_token, id_token, token_type, expires_in}
  GET  /requests    codes issued so far, newest last (specs use it to assert what the app sent)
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

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

CLIENT_ID = "e2e-google-client"
KEY_ID = "fake-google-1"
CODE_TTL = 300
LOCK = Lock()
CODES = {}
ISSUED = []

SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def b64int(value):
    return b64(value.to_bytes((value.bit_length() + 7) // 8, "big"))


def jwk(key):
    numbers = key.public_key().public_numbers()
    return {"kty": "RSA", "use": "sig", "alg": "RS256", "kid": KEY_ID, "n": b64int(numbers.n), "e": b64int(numbers.e)}


def sign(claims, key):
    header = b64(json.dumps({"alg": "RS256", "typ": "JWT", "kid": KEY_ID}).encode())
    payload = b64(json.dumps(claims).encode())
    signature = key.sign(f"{header}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{payload}.{b64(signature)}"


def pkce_matches(verifier, challenge):
    digest = b64(hashlib.sha256(verifier.encode()).digest())
    return hmac.compare_digest(digest, challenge)


def id_token(issuer, entry, secret):
    now = int(time.time())
    fault = entry["fault"]
    claims = {
        "iss": issuer,
        "aud": "someone-else" if fault == "wrong_audience" else entry["client_id"],
        "sub": entry["sub"],
        "email": entry["email"],
        "email_verified": entry["email_verified"],
        "name": entry["name"],
        "picture": "https://example.invalid/avatar.png",
        "nonce": "not-the-nonce" if fault == "wrong_nonce" else entry["nonce"],
        "iat": now,
        "exp": now - 60 if fault == "expired" else now + 3600,
    }
    if fault == "wrong_issuer":
        claims["iss"] = "https://evil.example"
    return sign(claims, OTHER_KEY if fault == "bad_signature" else SIGNING_KEY)


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Fake Google sign-in</title></head>
<body><main><h1>Fake Google sign-in</h1>
<form method="post" action="/authorize">
{hidden}
<p><label>Google email <input name="email" type="email" required></label></p>
<p><label>Google name <input name="name" value="Fake Google Person"></label></p>
<p><label>Google subject <input name="sub" placeholder="generated from the email"></label></p>
<p><label><input name="email_verified" type="checkbox" value="true" checked> Email verified</label></p>
<details><summary>Misbehave</summary>
<p><label>Fault <select name="fault"><option value="">none</option>
<option value="wrong_audience">wrong audience</option><option value="expired">expired token</option>
<option value="bad_signature">bad signature</option><option value="wrong_nonce">wrong nonce</option>
<option value="wrong_issuer">wrong issuer</option></select></label></p></details>
<p><button type="submit" name="decision" value="allow">Sign in</button>
<button type="submit" name="decision" value="deny" formnovalidate>Cancel</button></p>
</form></main></body></html>"""

HIDDEN = ("response_type", "client_id", "redirect_uri", "state", "nonce", "code_challenge", "code_challenge_method", "scope")


class Handler(BaseHTTPRequestHandler):
    issuer = ""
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

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/.well-known/openid-configuration":
            return self.json(200, {
                "issuer": self.issuer,
                "authorization_endpoint": f"{self.issuer}/authorize",
                "token_endpoint": f"{self.issuer}/token",
                "jwks_uri": f"{self.issuer}/jwks",
                "response_types_supported": ["code"],
                "subject_types_supported": ["public"],
                "id_token_signing_alg_values_supported": ["RS256"],
                "code_challenge_methods_supported": ["S256"],
            })
        if url.path == "/jwks":
            return self.json(200, {"keys": [jwk(SIGNING_KEY)]})
        if url.path == "/requests":
            with LOCK:
                return self.json(200, ISSUED)
        if url.path == "/authorize":
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            problem = self.authorize_problem(query)
            if problem:
                return self.send(400, problem, "text/plain")
            hidden = "".join(
                f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(query.get(k, ""))}">' for k in HIDDEN
            )
            return self.send(200, PAGE.format(hidden=hidden), "text/html; charset=utf-8")
        self.send(404, "not found", "text/plain")

    def authorize_problem(self, q):
        if q.get("response_type") != "code":
            return "response_type must be code"
        if q.get("client_id") != CLIENT_ID:
            return "unknown client_id"
        if not q.get("redirect_uri") or not q.get("state") or not q.get("nonce"):
            return "redirect_uri, state and nonce are required"
        if q.get("code_challenge_method") != "S256" or not q.get("code_challenge"):
            return "PKCE S256 is required"
        return None

    def do_POST(self):
        url = urlparse(self.path)
        data = self.form()
        if url.path == "/authorize":
            return self.authorize(data)
        if url.path == "/token":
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
                "client_id": data["client_id"],
                "redirect_uri": data["redirect_uri"],
                "nonce": data["nonce"],
                "challenge": data["code_challenge"],
                "email": email,
                "name": data.get("name") or "Fake Google Person",
                "sub": data.get("sub") or "g-" + hashlib.sha256(email.lower().encode()).hexdigest()[:20],
                "email_verified": data.get("email_verified") == "true",
                "fault": data.get("fault", ""),
                "expires": time.time() + CODE_TTL,
                "used": False,
            }
            with LOCK:
                CODES[code] = entry
                ISSUED.append({"email": email, "sub": entry["sub"], "email_verified": entry["email_verified"], "fault": entry["fault"], "scope": data.get("scope", "")})
            target["code"] = code
        sep = "&" if "?" in data["redirect_uri"] else "?"
        self.send(302, "", "text/plain", {"Location": f"{data['redirect_uri']}{sep}{urlencode(target)}"})

    def token(self, data):
        def refuse(error, status=400):
            self.json(status, {"error": error})

        if data.get("grant_type") != "authorization_code":
            return refuse("unsupported_grant_type")
        if data.get("client_id") != CLIENT_ID or not hmac.compare_digest(data.get("client_secret", ""), self.client_secret):
            return refuse("invalid_client", 401)
        with LOCK:
            entry = CODES.get(data.get("code", ""))
            if not entry or entry["used"] or entry["expires"] < time.time():
                return refuse("invalid_grant")
            entry["used"] = True
        if data.get("redirect_uri") != entry["redirect_uri"]:
            return refuse("invalid_grant")
        if not pkce_matches(data.get("code_verifier", ""), entry["challenge"]):
            return refuse("invalid_grant")
        self.json(200, {
            "access_token": secrets.token_urlsafe(24),
            "token_type": "Bearer",
            "expires_in": 3600,
            "scope": "openid email profile",
            "id_token": id_token(self.issuer, entry, self.client_secret),
        })


def self_test():
    claims = json.loads(base64.urlsafe_b64decode(id_token("http://x", {"client_id": CLIENT_ID, "sub": "s", "email": "a@b.c", "email_verified": True, "name": "n", "nonce": "z", "fault": ""}, "").split(".")[1] + "=="))
    assert claims["aud"] == CLIENT_ID and claims["nonce"] == "z"
    verifier = secrets.token_urlsafe(48)
    assert pkce_matches(verifier, b64(hashlib.sha256(verifier.encode()).digest()))
    assert not pkce_matches("other", b64(hashlib.sha256(verifier.encode()).digest()))
    token = id_token("http://x", {"client_id": CLIENT_ID, "sub": "s", "email": "a@b.c", "email_verified": True, "name": "n", "nonce": "z", "fault": ""}, "")
    head, body, sig = token.split(".")
    SIGNING_KEY.public_key().verify(base64.urlsafe_b64decode(sig + "=="), f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
    print("fake-google self-test ok")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9099)
    parser.add_argument("--issuer", default="http://fake-google:9099")
    parser.add_argument("--client-secret-file", default="/run/fake-google/client-secret")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    with open(args.client_secret_file, encoding="utf-8") as f:
        Handler.client_secret = f.read().strip()
    if not Handler.client_secret:
        sys.exit("client secret file is empty")
    Handler.issuer = args.issuer.rstrip("/")
    ThreadingHTTPServer(("0.0.0.0", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
