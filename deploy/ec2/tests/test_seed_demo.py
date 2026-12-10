"""Runs demo/seed_demo.py against an in-process fake of the gateway routes it uses.

Checks the call sequence (org, switch-org, create, mock callback, provisioning wait, database,
app, two deploys), idempotency (a second run creates nothing), the multi-cloud path (contract
callback shape with provider + identity) and the legacy single-cloud path (GCP/Azure skipped),
the refusal on a non-demo stack, and --purge.  Usage: python3 deploy/ec2/tests/test_seed_demo.py
"""

import json
import os
import subprocess
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

SEED = Path(__file__).resolve().parent.parent / "demo" / "seed_demo.py"

MULTI = {"demo_mode": True, "providers": [
    {"id": "aws", "compute": [{"id": "ecs_fargate"}, {"id": "eks"}]},
    {"id": "gcp", "compute": [{"id": "gke_autopilot"}, {"id": "cloud_run"}],
     "databases": [{"engine": "postgres", "versions": ["16", "15"], "instance_classes": ["db-g1-small", "db-custom-2-7680"]}]},
    {"id": "azure", "compute": [{"id": "aks"}, {"id": "container_apps"}],
     "databases": [{"engine": "redis", "versions": ["6"], "instance_classes": ["C0", "C1"]}]},
]}
LEGACY = {"demo_mode": True, "compute_types": [{"value": "ecs_fargate", "enabled": True},
                                               {"value": "eks", "enabled": False}]}


class Fake:
    def __init__(self, caps, races=False):
        self.caps = caps
        # races: the first infra create is 403 (org not propagated yet) and each app's first
        # deploy FAILS (environment not mirrored yet), as on a real stack.
        self.races = races
        self.forbidden_once = races
        self.retries = 0
        self.attempts = {}
        self.calls = []
        self.orgs, self.infras, self.dbs, self.apps, self.deploys = [], {}, {}, {}, {}
        self.callbacks = []


def handler_for(fake):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body=None):
            raw = json.dumps(body).encode() if body is not None else b""
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n)) if n else None

        def _route(self, method):
            url = urlparse(self.path)
            p = url.path.removeprefix("/api")
            body = self._body()
            fake.calls.append((method, p))
            auth = self.headers.get("Authorization", "")
            if p != "/infrastructures/onboarding/callback" and not auth.startswith("Bearer "):
                return self._send(401, {"error": "no token"})
            parts = [x for x in p.split("/") if x]
            if p == "/organizations" and method == "GET":
                return self._send(200, fake.orgs)
            if p == "/organizations" and method == "POST":
                org = {"id": str(uuid.uuid4()), "name": body["name"]}
                fake.orgs.append(org)
                return self._send(201, org)
            if p == "/auth/switch-org":
                assert body["refresh_token"], "switch-org needs the refresh token"
                return self._send(200, {"accessToken": "org-access", "refreshToken": "org-refresh"})
            if auth != "Bearer org-access":
                return self._send(403, {"error": "not org-scoped"})
            if p == "/infrastructures/capabilities":
                return self._send(200, fake.caps)
            if p == "/infrastructures/" and method == "GET":
                return self._send(200, list(fake.infras.values()))
            if p == "/infrastructures/" and method == "POST":
                if fake.forbidden_once:
                    fake.forbidden_once = False
                    return self._send(403, {"error": "Unauthorized"})
                if body["name"] == "acme-ops-in" and fake.races:
                    return self._send(422, {"detail": [{"type": "missing", "loc": ["body", "x"],
                                                        "msg": "Field required",
                                                        "input": {"onboarding_token": "SECRET-TOKEN"}}]})
                i = {"id": str(uuid.uuid4()), "name": body["name"], "cloud_provider": body["cloud_provider"],
                     "compute_type": body["compute_type"], "code": body["code"],
                     "is_cloud_authenticated": False, "current_policy_version": 9,
                     "onboarding_token": "tok-" + body["name"], "_status": "PENDING"}
                fake.infras[i["id"]] = i
                return self._send(201, i)
            if parts[:1] == ["infrastructures"] and len(parts) == 2 and method == "DELETE":
                fake.infras.pop(parts[1], None)
                return self._send(204)
            if parts[:1] == ["infrastructures"] and parts[2:] == ["logs"]:
                return self._send(200, {"status": fake.infras[parts[1]]["_status"]})
            if parts[:1] == ["infrastructures"] and parts[2:3] == ["databases"]:
                if method == "GET":
                    return self._send(200, [d for d in fake.dbs.values() if d["infra"] == parts[1]])
                if method == "POST":
                    d = {"id": str(uuid.uuid4()), "infra": parts[1], **body}
                    fake.dbs[d["id"]] = d
                    return self._send(202, d)
                assert body["confirm_name"] == fake.dbs[parts[3]]["name"]
                fake.dbs.pop(parts[3])
                return self._send(204)
            if p == "/applications/" and method == "GET":
                infra = parse_qs(url.query)["infrastructure_id"][0]
                return self._send(200, [a for a in fake.apps.values() if a["infrastructure_id"] == infra])
            if p == "/applications/" and method == "POST":
                a = {"id": str(uuid.uuid4()), "status": "CREATED", **body}
                fake.apps[a["id"]] = a
                fake.deploys[a["id"]] = []
                return self._send(201, a)
            if parts[:1] == ["applications"] and len(parts) == 2 and method == "GET":
                return self._send(200, fake.apps[parts[1]])
            if parts[:1] == ["applications"] and len(parts) == 2 and method == "DELETE":
                fake.apps.pop(parts[1])
                return self._send(204)
            if parts[2:] == ["deploy"]:
                fake.attempts[parts[1]] = fake.attempts.get(parts[1], 0) + 1
                if fake.races and fake.attempts[parts[1]] == 1:
                    fake.apps[parts[1]]["status"] = "FAILED"
                else:
                    fake.deploys[parts[1]].append({"id": str(uuid.uuid4()), "status": "SUCCEEDED"})
                    fake.apps[parts[1]]["status"] = "ACTIVE"
                return self._send(202, {"status": "queued"})
            if parts[2:] == ["retry"]:
                if fake.apps[parts[1]]["status"] != "FAILED":
                    return self._send(409, {"error": "Only a failed deployment can be retried"})
                fake.retries += 1
                fake.deploys[parts[1]].append({"id": str(uuid.uuid4()), "status": "SUCCEEDED"})
                fake.apps[parts[1]]["status"] = "ACTIVE"
                return self._send(202, {"status": "queued"})
            if parts[2:] == ["deployments"]:
                return self._send(200, fake.deploys[parts[1]])
            return self._send(404, {"error": f"unhandled {method} {p}"})

        def do_GET(self):
            self._route("GET")

        def do_POST(self):
            if self.path.endswith("/onboarding/callback"):
                body = self._body()
                fake.callbacks.append(body)
                infra = fake.infras[body["infra_id"]]
                assert body["onboarding_token"] == infra["onboarding_token"] and body["mock"] is True
                infra["is_cloud_authenticated"] = True
                infra["_status"] = "ACTIVE"
                return self._send(202, {"status": "queued"})
            self._route("POST")

        def do_DELETE(self):
            self._route("DELETE")

    return H


def run(fake, purge=False):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(fake))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    env = dict(os.environ, DEMO_API=f"http://127.0.0.1:{srv.server_port}/api",
               DEMO_ACCESS_TOKEN="user-access", DEMO_REFRESH_TOKEN="user-refresh",
               DEMO_PURGE="1" if purge else "0", DEMO_PROVISION_TIMEOUT="20",
               DEMO_SETTLE_SECONDS="0", DEMO_PROPAGATION_TIMEOUT="10")
    out = subprocess.run([sys.executable, str(SEED)], env=env, capture_output=True, text=True, timeout=120)
    srv.shutdown()
    return out


fails = 0


def check(what, cond, detail=""):
    global fails
    print(("ok    " if cond else "FAIL  ") + what + ("" if cond else f"\n{detail}"))
    fails += 0 if cond else 1


multi = Fake(MULTI)
r = run(multi)
check("multi-cloud seed exits 0", r.returncode == 0, r.stdout + r.stderr)
check("one org created", [o["name"] for o in multi.orgs] == ["Acme Robotics"])
check("three infrastructures, one per cloud",
      sorted(i["cloud_provider"] for i in multi.infras.values()) == ["aws", "azure", "gcp"])
check("compute preference honoured (ecs_fargate, gke_autopilot, container_apps)",
      sorted(i["compute_type"] for i in multi.infras.values()) == ["container_apps", "ecs_fargate", "gke_autopilot"])
aws_cb = next(cb for cb in multi.callbacks if cb.get("provider") == "aws")
check("every callback has the scripts' shape, account_id = the infrastructure's code",
      all(set(cb) == {"infra_id", "onboarding_token", "provider", "account_id", "identity", "policy_version", "mock"}
          and cb["account_id"] == multi.infras[cb["infra_id"]]["code"] for cb in multi.callbacks))
gcp_cb = next(cb for cb in multi.callbacks if cb.get("provider") == "gcp")
check("GCP callback has provider + identity (project_id, service_account_email)",
      set(gcp_cb["identity"]) == {"project_id", "project_number", "service_account_email"})
az_cb = next(cb for cb in multi.callbacks if cb.get("provider") == "azure")
check("Azure callback identity (tenant_id, subscription_id, client_id)",
      set(az_cb["identity"]) == {"tenant_id", "subscription_id", "client_id", "resource_group"})
check("policy version reported from the create response", all(cb["policy_version"] == 9 for cb in multi.callbacks))
check("three databases", len(multi.dbs) == 3)
features = next(d for d in multi.dbs.values() if d["name"] == "features-db")
cache = next(d for d in multi.dbs.values() if d["name"] == "session-cache")
check("an unpublished instance class falls back to the first published one",
      features["instance_class"] == "db-g1-small" and features["engine_version"] == "16")
check("a published preference is kept; an unpublished version falls back (redis 7.1 -> 6, C1 kept)",
      cache["engine_version"] == "6" and cache["instance_class"] == "C1", cache)
deploys_by_name = {multi.apps[k]["name"]: len(v) for k, v in multi.deploys.items()}
check("four apps; storefront deployed twice (rollback target), the rest once (build budget)",
      deploys_by_name == {"storefront": 2, "orders-api": 1, "recommendations": 1, "fleet-telemetry": 1}, deploys_by_name)
check("session printed for the sign-in link", 'DEMO_SESSION {"access_token": "org-access"' in r.stdout)

r2 = run(multi)
check("re-run exits 0", r2.returncode == 0, r2.stdout + r2.stderr)
check("re-run creates nothing new", len(multi.infras) == 3 and len(multi.apps) == 4 and len(multi.dbs) == 3
      and sum(len(d) for d in multi.deploys.values()) == 5)

r3 = run(multi, purge=True)
check("purge exits 0", r3.returncode == 0, r3.stdout + r3.stderr)
check("purge removes infrastructures, apps and databases", not multi.infras and not multi.apps and not multi.dbs)

legacy = Fake(LEGACY)
r4 = run(legacy)
check("single-cloud build seeds AWS and exits 0", r4.returncode == 0, r4.stdout + r4.stderr)
check("single-cloud build skips GCP and Azure",
      "skip  gcp" in r4.stdout and "skip  azure" in r4.stdout and len(legacy.infras) == 1)

gated = Fake({"demo_mode": True, "providers": [
    {"id": "aws", "available": True, "compute": [{"id": "ecs_fargate", "enabled": False}, {"id": "eks", "enabled": True}]},
    {"id": "gcp", "available": False, "compute": [{"id": "gke_autopilot", "enabled": True}]},
    {"id": "azure", "available": True, "compute": [{"id": "container_apps", "enabled": True}]},
]})
r6 = run(gated)
check("unavailable providers are skipped, disabled compute is not chosen",
      r6.returncode == 0 and "skip  gcp" in r6.stdout
      and sorted((i["cloud_provider"], i["compute_type"]) for i in gated.infras.values())
      == [("aws", "eks"), ("azure", "container_apps")], r6.stdout)

racy = Fake(MULTI, races=True)
r7 = run(racy)
check("a 403 while the new org propagates is retried", any(i["name"] == "acme-prod-us" for i in racy.infras.values()))
check("a failed first deploy is retried once and ends ACTIVE",
      racy.retries >= 1 and all(a["status"] == "ACTIVE" for a in racy.apps.values()), r7.stdout)
check("echoed request input (onboarding token) never reaches the output",
      "SECRET-TOKEN" not in r7.stdout + r7.stderr and "acme-ops-in infrastructure: HTTP 422" in r7.stdout, r7.stdout)

prod = Fake({**LEGACY, "demo_mode": False})
r5 = run(prod)
check("refuses a stack that is not in demo mode", r5.returncode == 1 and not prod.infras, r5.stdout)

print("seed_demo tests OK" if not fails else f"{fails} seed_demo check(s) failed")
sys.exit(1 if fails else 0)
