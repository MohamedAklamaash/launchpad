"""Launchpad in-cluster agent for a bring-your-own Kubernetes cluster that Launchpad cannot dial.

Runs as one Deployment in the Launchpad namespace, as the launchpad-deployer ServiceAccount.
It opens no port. It long-polls Launchpad over outbound HTTPS with a per-cluster agent token,
receives one signed command at a time, verifies the Ed25519 signature with the public key it was
installed with, checks the command against an allowlist derived from the Launchpad policy (its own
namespace only, the verbs the Role grants, nothing else), runs it against the in-cluster API
server with its projected ServiceAccount token, and posts the status and JSON body back.

Security properties it enforces on its own, independent of RBAC:
- unsigned, mis-signed, expired, replayed, or foreign-infrastructure commands are refused;
- a command may only touch this namespace (from the downward API), with a verb the policy grants
  for that resource; cluster-wide reads are allowed only when the installed rules say so;
- it never follows redirects, never prints a token, and exits when Launchpad says its token is gone.

Standard library plus `cryptography` (Ed25519); no Kubernetes client, no shell.
"""
import base64
import hashlib
import json
import logging
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

VERSION = "1"
# Relative to LAUNCHPAD_URL, the Launchpad API base (https://<launchpad>/api through the gateway).
POLL_PATH = "/infrastructures/agents/k8s/poll/"
RESULT_PATH = "/infrastructures/agents/k8s/result/"
API_SERVER = os.environ.get("LAUNCHPAD_AGENT_API_SERVER", "https://kubernetes.default.svc")
SA_DIR = "/var/run/secrets/kubernetes.io/serviceaccount"
MAX_SKEW_SECONDS = 60
MAX_BODY_BYTES = 4 * 1024 * 1024
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
SEEN_IDS = 4096
POLL_TIMEOUT = 40
API_TIMEOUT = 60
METHOD_VERBS = {"GET": None, "POST": "create", "PATCH": "patch", "PUT": "update", "DELETE": None}
_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,252}$")
_WATCH_PARAMS = ("watch", "follow")

log = logging.getLogger("launchpad-agent")


class Refused(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def _opener(cafile=None, insecure_http=False):
    handlers = [_NoRedirect()]
    if cafile:
        context = ssl.create_default_context(cafile=cafile)
    else:
        context = ssl.create_default_context()
    handlers.append(urllib.request.HTTPSHandler(context=context))
    if not insecure_http:
        handlers.append(urllib.request.HTTPHandler())  # present, but refused by _check_scheme
    return urllib.request.build_opener(*handlers)


def canonical(command: dict) -> bytes:
    """The bytes Launchpad signed: a fixed subset of fields, sorted keys, no whitespace."""
    fields = {k: command[k] for k in ("id", "infra_id", "method", "path", "query", "body_sha256", "iat", "exp")}
    return json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()


def body_digest(body) -> str:
    if body is None:
        return ""
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class Verifier:
    def __init__(self, public_key_b64: str, infra_id: str, *, clock=time.time):
        self.key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64))
        self.infra_id = infra_id
        self.clock = clock
        self.seen: OrderedDict[str, float] = OrderedDict()

    def verify(self, command: dict) -> None:
        for field in ("id", "infra_id", "method", "path", "query", "body_sha256", "iat", "exp", "signature"):
            if field not in command:
                raise Refused(f"command lacks {field}")
        if command["infra_id"] != self.infra_id:
            raise Refused("command is for another infrastructure")
        now = self.clock()
        if not isinstance(command["exp"], int | float) or command["exp"] < now - MAX_SKEW_SECONDS:
            raise Refused("command expired")
        if not isinstance(command["iat"], int | float) or command["iat"] > now + MAX_SKEW_SECONDS:
            raise Refused("command issued in the future")
        if command["exp"] - command["iat"] > 15 * 60:
            raise Refused("command validity window too long")
        try:
            self.key.verify(base64.b64decode(command["signature"]), canonical(command))
        except (InvalidSignature, ValueError, TypeError):
            raise Refused("bad signature") from None
        if body_digest(command.get("body")) != command["body_sha256"]:
            raise Refused("body does not match its digest")
        self._remember(command["id"], command["exp"])

    def _remember(self, command_id: str, exp: float) -> None:
        now = self.clock()
        for stale in [cid for cid, until in self.seen.items() if until < now - MAX_SKEW_SECONDS]:
            del self.seen[stale]
        if command_id in self.seen:
            raise Refused("command already executed (replay)")
        self.seen[command_id] = exp
        while len(self.seen) > SEEN_IDS:
            self.seen.popitem(last=False)


class Allowlist:
    """(method, path) -> allowed, from the policy's Role rules (namespaced) and optional cluster-wide
    read rules. Rules are plain data: [{apiGroups, resources, verbs, resourceNames?}]."""

    def __init__(self, namespace: str, namespace_rules: list, cluster_rules: list | None = None):
        if not _SAFE_SEGMENT.match(namespace or ""):
            raise ValueError("namespace is not a DNS label")
        self.namespace = namespace
        self.namespace_rules = list(namespace_rules)
        self.cluster_rules = list(cluster_rules or [])

    @staticmethod
    def _parse(path: str) -> dict:
        parsed = urllib.parse.urlsplit(path)
        if parsed.scheme or parsed.netloc or parsed.fragment or not parsed.path.startswith("/"):
            raise Refused("path must be absolute and relative to the API server")
        segments = [urllib.parse.unquote(s) for s in parsed.path.split("/")[1:]]
        if any(not _SAFE_SEGMENT.match(s) for s in segments):
            raise Refused("path has an unsafe segment")
        if segments == ["version"]:
            return {"kind": "version"}
        if segments == ["apis", "authorization.k8s.io", "v1", "selfsubjectaccessreviews"]:
            return {"kind": "ssar"}
        if segments[:2] == ["api", "v1"]:
            group, rest = "", segments[2:]
        elif len(segments) >= 3 and segments[0] == "apis":
            group, rest = segments[1], segments[3:]
        else:
            raise Refused("path is not a Kubernetes API path")
        scope, namespace = "cluster", None
        if rest[:1] == ["namespaces"] and len(rest) > 2:
            scope, namespace, rest = "namespaced", rest[1], rest[2:]
        if not rest:
            raise Refused("path names no resource")
        resource, name, subresource = rest[0], rest[1] if len(rest) > 1 else None, rest[2] if len(rest) > 2 else None
        if len(rest) > 3:
            raise Refused("path is deeper than resource/name/subresource")
        return {"kind": "resource", "group": group, "scope": scope, "namespace": namespace,
                "resource": resource, "name": name, "subresource": subresource}

    @staticmethod
    def _verb(method: str, name: str | None, query: list) -> str:
        # Long-lived streams never fit a request/response command; the clients send
        # watch=false / follow=false routinely, so only a true value is refused.
        if any(k in _WATCH_PARAMS and str(v).lower() in ("1", "true", "yes") for k, v in query):
            raise Refused("watch and follow are not allowed")
        if method == "GET":
            return "get" if name else "list"
        if method == "DELETE":
            return "delete" if name else "deletecollection"
        verb = METHOD_VERBS.get(method)
        if verb is None:
            raise Refused(f"method {method} is not allowed")
        return verb

    def check(self, method: str, path: str, query: list) -> None:
        method = method.upper()
        parsed = self._parse(path)
        if parsed["kind"] == "version":
            if method != "GET":
                raise Refused("only GET /version")
            return
        if parsed["kind"] == "ssar":
            if method != "POST":
                raise Refused("only POST selfsubjectaccessreviews")
            return
        verb = self._verb(method, parsed["name"], query)
        resource = parsed["resource"] + (f"/{parsed['subresource']}" if parsed["subresource"] else "")
        if parsed["scope"] == "namespaced":
            if parsed["namespace"] != self.namespace:
                raise Refused("another namespace")
            rules = self.namespace_rules
        else:
            if verb not in ("get", "list"):
                raise Refused("cluster-wide writes are never allowed")
            rules = self.cluster_rules
        for rule in rules:
            if parsed["group"] not in rule.get("apiGroups", []):
                continue
            if resource not in rule.get("resources", []):
                continue
            if verb not in rule.get("verbs", []):
                continue
            names = rule.get("resourceNames")
            if names and parsed["name"] not in names:
                continue
            return
        raise Refused(f"{verb} {resource} is outside the Launchpad policy")


class Agent:
    def __init__(self, config: dict):
        self.url = config["url"].rstrip("/")
        self.infra_id = config["infra_id"]
        self.token = config["token"]
        self.namespace = config["namespace"]
        self.verifier = Verifier(config["public_key"], self.infra_id)
        self.allowlist = Allowlist(self.namespace, config["namespace_rules"], config.get("cluster_rules"))
        self.sa_token_path = config.get("sa_token_path", f"{SA_DIR}/token")
        self.sa_ca_path = config.get("sa_ca_path", f"{SA_DIR}/ca.crt")
        self.api_server = config.get("api_server", API_SERVER).rstrip("/")
        # LAUNCHPAD_AGENT_ALLOW_HTTP=1 is a test-only switch (the kind lane's stand-in Launchpad and
        # API server speak plain HTTP on loopback); a real install always uses https for both.
        self.allow_http = bool(config.get("allow_http", False))
        _check_scheme(self.url, self.allow_http)
        _check_scheme(self.api_server, self.allow_http)
        self.launchpad = _opener(insecure_http=self.allow_http)
        self._cluster = None

    @property
    def cluster(self):
        if self._cluster is None:
            self._cluster = _opener(cafile=self.sa_ca_path if self.api_server.startswith("https://") else None,
                                    insecure_http=self.allow_http)
        return self._cluster

    def poll_once(self) -> bool:
        """One poll. Returns False when Launchpad has revoked this agent (401)."""
        request = urllib.request.Request(
            f"{self.url}{POLL_PATH}", method="POST",
            data=json.dumps({"infra_id": self.infra_id, "agent_version": VERSION, "namespace": self.namespace}).encode(),
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json",
                     "User-Agent": f"launchpad-k8s-agent/{VERSION}"},
        )
        try:
            with self.launchpad.open(request, timeout=POLL_TIMEOUT) as response:
                if response.status == 204:
                    return True
                command = json.loads(response.read(MAX_BODY_BYTES).decode())
        except urllib.error.HTTPError as e:
            if e.code == 401:
                log.error("Launchpad no longer accepts this agent's token; exiting")
                return False
            log.warning("poll failed: HTTP %s", e.code)
            time.sleep(5)
            return True
        except (urllib.error.URLError, OSError, ValueError) as e:
            log.warning("poll failed: %s", type(e).__name__)
            time.sleep(5)
            return True
        self.handle(command.get("command") or command)
        return True

    def handle(self, command: dict) -> None:
        command_id = str(command.get("id") or "")
        try:
            self.verifier.verify(command)
            query = [(str(k), str(v)) for k, v in (command.get("query") or [])]
            self.allowlist.check(command["method"], command["path"], query)
            status, body = self.execute(command["method"].upper(), command["path"], query, command.get("body"))
            result = {"infra_id": self.infra_id, "command_id": command_id, "status": status, "body": body}
        except Refused as e:
            log.warning("refused command %s: %s", command_id, e)
            result = {"infra_id": self.infra_id, "command_id": command_id, "status": 0, "error": f"refused: {e}"}
        except Exception as e:
            log.warning("command %s failed: %s", command_id, type(e).__name__)
            result = {"infra_id": self.infra_id, "command_id": command_id, "status": 0, "error": type(e).__name__}
        self.report(result)

    def execute(self, method: str, path: str, query: list, body) -> tuple[int, dict]:
        url = f"{self.api_server}{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        with open(self.sa_token_path) as handle:
            sa_token = handle.read().strip()
        headers = {"Authorization": f"Bearer {sa_token}", "Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = (
                "application/strategic-merge-patch+json" if method == "PATCH" else "application/json"
            )
        request = urllib.request.Request(url, method=method, data=data, headers=headers)
        try:
            with self.cluster.open(request, timeout=API_TIMEOUT) as response:
                return response.status, _json_or_text(response.read(MAX_RESPONSE_BYTES))
        except urllib.error.HTTPError as e:
            return e.code, _json_or_text(e.read(MAX_RESPONSE_BYTES))

    def report(self, result: dict) -> None:
        request = urllib.request.Request(
            f"{self.url}{RESULT_PATH}", method="POST", data=json.dumps(result).encode(),
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
        )
        try:
            with self.launchpad.open(request, timeout=POLL_TIMEOUT):
                pass
        except (urllib.error.URLError, OSError) as e:
            log.warning("could not report command %s: %s", result.get("command_id"), type(e).__name__)

    def run(self) -> int:
        log.info("launchpad agent %s for infrastructure %s, namespace %s, polling %s",
                 VERSION, self.infra_id, self.namespace, self.url)
        while self.poll_once():
            pass
        return 3


def _check_scheme(url: str, allow_http: bool) -> None:
    scheme = urllib.parse.urlsplit(url).scheme
    if scheme == "https" or (scheme == "http" and allow_http):
        return
    raise ValueError(f"{url} must be https://")


def _json_or_text(raw: bytes) -> dict:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return {"text": raw.decode("utf-8", "replace")}
    return parsed if isinstance(parsed, dict) else {"items": parsed}


def load_config(env=os.environ) -> dict:
    def read(path):
        with open(path) as handle:
            return handle.read().strip()

    rules = json.loads(read(env.get("LAUNCHPAD_AGENT_RULES_FILE", "/etc/launchpad/rules.json")))
    return {
        "url": env["LAUNCHPAD_URL"],
        "infra_id": env["LAUNCHPAD_INFRA_ID"],
        "token": read(env.get("LAUNCHPAD_AGENT_TOKEN_FILE", "/var/run/launchpad/token")),
        "public_key": env["LAUNCHPAD_AGENT_PUBLIC_KEY"],
        "namespace": env.get("LAUNCHPAD_NAMESPACE") or read(f"{SA_DIR}/namespace"),
        "namespace_rules": rules.get("namespace_rules", []),
        "cluster_rules": rules.get("cluster_rules", []),
        "allow_http": env.get("LAUNCHPAD_AGENT_ALLOW_HTTP") == "1",
    }


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    return Agent(load_config()).run()


if __name__ == "__main__":
    sys.exit(main())
