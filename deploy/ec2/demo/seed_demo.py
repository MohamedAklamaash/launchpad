"""Seed a believable demo organization through Launchpad's own public API.

Runs inside the gateway container (seed-demo.sh pipes it in): stdlib only, talks to the gateway
on 127.0.0.1:8000, so it exercises exactly the routes the dashboard uses. Needs a demo-mode stack
(DEPLOY_ENV=demo, MODE=dev): every cloud call is simulated and nothing touches a real account.

For each cloud the deployment offers it creates one infrastructure, connects it the way the
onboarding script does in mock mode (same callback, `mock: true`), waits for the simulated
provisioning, then adds a database and apps and deploys each app once, storefront twice (so there
is history to roll back to). Every build counts toward PLATFORM_BUILD_MAX_PER_USER_PER_HOUR (default
20) for the demo owner, so the seed spends as few as it can. Re-running is safe: existing rows are found by name and reused.

Input (environment): DEMO_ACCESS_TOKEN, DEMO_REFRESH_TOKEN (from seed-user.mjs),
DEMO_ORG_NAME (default "Acme Robotics"), DEMO_PURGE=1 to delete the seeded infrastructures.
Output: progress lines, then `DEMO_SESSION {"access_token", "refresh_token"}` for the org-scoped
session (seed-demo.sh turns it into a sign-in link). Exit 1 if any step failed.
"""

import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

API = os.environ.get("DEMO_API", "http://127.0.0.1:8000/api")
ORG_NAME = os.environ.get("DEMO_ORG_NAME", "Acme Robotics")
PROVISION_TIMEOUT = int(os.environ.get("DEMO_PROVISION_TIMEOUT", "240"))
# A new organization and a just-provisioned environment reach the other services through
# events, a few seconds after the API that created them answers.
SETTLE_SECONDS = float(os.environ.get("DEMO_SETTLE_SECONDS", "8"))
PROPAGATION_TIMEOUT = float(os.environ.get("DEMO_PROPAGATION_TIMEOUT", "60"))

# One infrastructure per cloud. compute is a preference list: the first one the deployment
# offers wins, so the seed works before and after the multi-cloud capabilities land.
PLAN = [
    {
        "provider": "aws",
        "name": "acme-prod-us",
        "compute": ["ecs_fargate", "eks"],
        "region": "us-east-1",
        "databases": [
            {"name": "orders-db", "engine": "postgres", "engine_version": "16",
             "instance_class": "db.t3.micro", "allocated_storage": 20},
        ],
        "apps": [
            {"name": "storefront", "repo": "https://github.com/acme-robotics/storefront", "port": 3000, "deploys": 2,
             "envs": {"NODE_ENV": "production", "PUBLIC_API_URL": "https://api.acme-robotics.example"}},
            {"name": "orders-api", "repo": "https://github.com/acme-robotics/orders-api", "port": 8080,
             "envs": {"LOG_LEVEL": "info"}},
        ],
    },
    {
        "provider": "gcp",
        "name": "acme-ml-eu",
        "compute": ["gke_autopilot", "cloud_run"],
        "region": "europe-west1",
        "databases": [
            {"name": "features-db", "engine": "postgres", "engine_version": "16",
             "instance_class": "db-custom-1-3840", "allocated_storage": 20},
        ],
        "apps": [
            {"name": "recommendations", "repo": "https://github.com/acme-robotics/recommendations",
             "port": 8000, "envs": {"MODEL_BUCKET": "acme-models-eu"}},
        ],
    },
    {
        "provider": "azure",
        "name": "acme-ops-in",
        "compute": ["container_apps", "aks"],
        "region": "centralindia",
        "databases": [
            {"name": "session-cache", "engine": "redis", "engine_version": "7.1",
             "instance_class": "C1"},
        ],
        "apps": [
            {"name": "fleet-telemetry", "repo": "https://github.com/acme-robotics/fleet-telemetry",
             "port": 8080, "envs": {"INGEST_BATCH": "500"}},
        ],
    },
]

failures = []


def log(msg):
    print(msg, flush=True)


def _scrub(body):
    """Validation errors echo the request (`input`), which can hold an onboarding token."""
    try:
        data = json.loads(body)
    except ValueError:
        return body[:300]
    if isinstance(data, dict) and isinstance(data.get("detail"), list):
        data["detail"] = [{k: v for k, v in d.items() if k not in ("input", "ctx")} if isinstance(d, dict) else d
                          for d in data["detail"]]
    return json.dumps(data)[:300]


class ApiError(Exception):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {_scrub(body)}")
        self.status = status
        self.body = body


class Client:
    def __init__(self, access, refresh):
        self.access = access
        self.refresh = refresh

    def call(self, method, path, body=None, auth=True):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(f"{API}{path}", data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if auth:
            req.add_header("Authorization", f"Bearer {self.access}")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode() or "null"
                return json.loads(raw) if raw.strip() else None
        except urllib.error.HTTPError as e:
            raise ApiError(e.code, e.read().decode(errors="replace")) from None


def tokens_of(payload):
    payload = payload or {}
    return (payload.get("access_token") or payload.get("accessToken"),
            payload.get("refresh_token") or payload.get("refreshToken"))


def step(what, fn):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 - every failure is reported, the seed carries on
        failures.append(f"{what}: {e}")
        log(f"FAIL  {what}: {e}")
        return None


def as_list(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("results", "items", "data", "organizations"):
            if isinstance(payload.get(key), list):
                return payload[key]
    return []


def use_org(c):
    orgs = as_list(c.call("GET", "/organizations"))
    org = next((o for o in orgs if o.get("name") == ORG_NAME), None)
    if org is None:
        org = c.call("POST", "/organizations", {"name": ORG_NAME})
        log(f"ok    created organization {ORG_NAME}")
    else:
        log(f"ok    organization {ORG_NAME} exists")
    org_id = org.get("id") or org.get("organization_id")
    switched = c.call("POST", "/auth/switch-org",
                      {"organization_id": org_id, "refresh_token": c.refresh})
    c.access, c.refresh = tokens_of(switched)
    if not c.access:
        raise RuntimeError("switch-org returned no tokens")
    return org_id


def offered(c):
    """{provider: [compute ids]} this deployment accepts, from /infrastructures/capabilities."""
    caps = c.call("GET", "/infrastructures/capabilities") or {}
    if isinstance(caps.get("providers"), list):
        return {
            p["id"]: [x["id"] for x in p.get("compute", []) if x.get("enabled", True)]
            for p in caps["providers"] if p.get("available", True)
        }, caps
    legacy = [x["value"] for x in caps.get("compute_types", []) if x.get("enabled", True)]
    return {"aws": legacy}, caps


def _aws_identity(seed):
    account = "4" + str(int(seed[:15], 16))[:11].zfill(11)
    return account, {"account_id": account}


def _gcp_identity(seed):
    project = f"acme-ml-prod-{seed[:6]}"
    return project, {"project_id": project, "project_number": str(int(seed[6:18], 16))[:12],
                     "service_account_email": f"launchpad-deployer@{project}.iam.gserviceaccount.com"}


def _azure_identity(seed):
    subscription = str(uuid.UUID(seed[:32]))
    return subscription, {"tenant_id": str(uuid.UUID(seed[32:64])), "subscription_id": subscription,
                          "client_id": str(uuid.UUID(hashlib.md5(seed.encode()).hexdigest())),
                          "resource_group": f"launchpad-{seed[:12]}"}


# Demo fixtures only: what each provider's onboarding script would report. Returns
# (code, identity): code is the infrastructure's unique account/project/subscription id.
IDENTITY_FIXTURES = {"aws": _aws_identity, "gcp": _gcp_identity, "azure": _azure_identity}


def identity_for(provider, org_id):
    seed = hashlib.sha256(f"{org_id}:{provider}".encode()).hexdigest()
    return IDENTITY_FIXTURES[provider](seed)


def find_infra(c, name):
    return next((i for i in as_list(c.call("GET", "/infrastructures/")) if i.get("name") == name), None)


def connect(c, infra, plan, code, identity):
    # The same body every onboarding script posts in mock mode: account_id is the binding value
    # (the infrastructure's code) for every provider, identity the provider's own fields.
    body = {"infra_id": infra["id"], "onboarding_token": infra["onboarding_token"],
            "provider": plan["provider"], "account_id": code, "identity": identity,
            "policy_version": infra.get("current_policy_version"), "mock": True}
    c.call("POST", "/infrastructures/onboarding/callback", body, auth=False)


def wait_active(c, infra_id, name):
    deadline = time.time() + PROVISION_TIMEOUT
    state = "?"
    while time.time() < deadline:
        try:
            state = (c.call("GET", f"/infrastructures/{infra_id}/logs") or {}).get("status", "?")
        except ApiError as e:
            state = f"HTTP {e.status}"
        if state == "ACTIVE":
            log(f"ok    {name}: provisioned (ACTIVE)")
            time.sleep(SETTLE_SECONDS)
            return True
        if state == "ERROR":
            break
        time.sleep(5)
    raise RuntimeError(f"{name} did not reach ACTIVE (last status {state})")


def ensure_infra(c, plan, org_id, compute):
    infra = find_infra(c, plan["name"])
    if infra and infra.get("is_cloud_authenticated"):
        log(f"ok    {plan['name']}: exists and is connected")
        return infra
    if infra:
        raise RuntimeError(f"{plan['name']} exists but never connected; purge and re-seed")
    code, identity = identity_for(plan["provider"], org_id)
    body = {"name": plan["name"], "cloud_provider": plan["provider"], "compute_type": compute,
            "region": plan["region"], "max_cpu": 8, "max_memory": 16, "code": code}
    deadline = time.time() + PROPAGATION_TIMEOUT
    while True:
        try:
            created = c.call("POST", "/infrastructures/", body)
            break
        except ApiError as e:
            # 403 until the services have consumed the new organization's events.
            if e.status != 403 or time.time() > deadline:
                raise
            time.sleep(3)
    log(f"ok    {plan['name']}: created ({plan['provider']}, {compute}, {plan['region']})")
    connect(c, created, plan, code, identity)
    log(f"ok    {plan['name']}: connected (simulated {plan['provider']} onboarding script)")
    return created


def database_spec(caps, provider, spec):
    """Keep the seed's preferred version and instance class when the deployment publishes them
    for this provider/engine; otherwise fall back to the first one it publishes."""
    for p in caps.get("providers") or []:
        if p.get("id") != provider:
            continue
        for db in p.get("databases", []):
            if db.get("engine") != spec["engine"]:
                continue
            out = dict(spec)
            for key, published in (("engine_version", db.get("versions")), ("instance_class", db.get("instance_classes"))):
                if published and spec.get(key) not in published:
                    out[key] = published[0]
            return out
    return spec


def ensure_database(c, infra_id, infra_name, spec):
    existing = as_list(c.call("GET", f"/infrastructures/{infra_id}/databases/"))
    if any(d.get("name") == spec["name"] for d in existing):
        log(f"ok    {infra_name}/{spec['name']}: database exists")
        return
    body = {k: v for k, v in spec.items() if v is not None}
    c.call("POST", f"/infrastructures/{infra_id}/databases/", body)
    log(f"ok    {infra_name}/{spec['name']}: {spec['engine']} database requested")


def ensure_app(c, infra_id, infra_name, spec):
    apps = as_list(c.call("GET", f"/applications/?infrastructure_id={infra_id}"))
    app = next((a for a in apps if a.get("name") == spec["name"]), None)
    if app is None:
        app = c.call("POST", "/applications/", {
            "name": spec["name"], "infrastructure_id": infra_id, "project_remote_url": spec["repo"],
            "project_branch": "main", "dockerfile_path": "Dockerfile", "port": spec["port"],
            "alloted_cpu": 0.5, "alloted_memory": 1, "envs": spec["envs"],
        })
        log(f"ok    {infra_name}/{spec['name']}: app created")
    label = f"{infra_name}/{spec['name']}"
    wanted = spec.get("deploys", 1)
    done = len(deployments_of(c, app["id"]))
    if done < wanted and (c.call("GET", f"/applications/{app['id']}") or {}).get("status") == "FAILED":
        c.call("POST", f"/applications/{app['id']}/retry")   # a failed deploy from an earlier run
        log(f"ok    {label}: retried the earlier failed deploy")
        done = wait_deployment(c, app["id"], done, label)
    while done < wanted:
        c.call("POST", f"/applications/{app['id']}/deploy")
        log(f"ok    {label}: deploy {done + 1} queued")
        done = wait_deployment(c, app["id"], done, label)


def deployments_of(c, app_id):
    # Only successful deploys become deployment records.
    return as_list(c.call("GET", f"/applications/{app_id}/deployments"))


def wait_deployment(c, app_id, before, label):
    """Wait until one more successful deployment exists. A deploy queued before the new
    environment reached application-service fails; it is retried once after SETTLE_SECONDS."""
    started = time.time()
    retried = False
    while time.time() < started + PROVISION_TIMEOUT:
        count = len(deployments_of(c, app_id))
        if count > before:
            log(f"ok    {label}: deployment {count} succeeded")
            return count
        status = (c.call("GET", f"/applications/{app_id}") or {}).get("status")
        if status == "FAILED" and time.time() - started >= SETTLE_SECONDS:
            if retried:
                raise RuntimeError(f"{label}: deploy failed after one retry")
            c.call("POST", f"/applications/{app_id}/retry")
            log(f"ok    {label}: deploy failed once, retried")
            retried, started = True, time.time()
        time.sleep(3)
    raise RuntimeError(f"{label}: no new deployment within {PROVISION_TIMEOUT}s")


def delete_infrastructure(c, infra_id):
    deadline = time.time() + PROVISION_TIMEOUT
    while True:
        try:
            c.call("DELETE", f"/infrastructures/{infra_id}")
            return True
        except Exception as exc:
            if "409" not in str(exc) or time.time() >= deadline:
                raise
            time.sleep(5)


def purge(c):
    names = {p["name"] for p in PLAN}
    for infra in as_list(c.call("GET", "/infrastructures/")):
        if infra.get("name") not in names:
            continue
        for app in as_list(c.call("GET", f"/applications/?infrastructure_id={infra['id']}")):
            step(f"delete app {app.get('name')}", lambda a=app: c.call("DELETE", f"/applications/{a['id']}"))
        apps_path = f"/applications/?infrastructure_id={infra['id']}"
        deadline = time.time() + PROVISION_TIMEOUT
        while as_list(c.call("GET", apps_path)) and time.time() < deadline:
            time.sleep(3)
        dbs_path = f"/infrastructures/{infra['id']}/databases/"
        for db in as_list(c.call("GET", dbs_path)):
            if db.get("status") not in ("DELETING", "DELETED"):
                step(f"delete database {db.get('name')}", lambda d=db: c.call(
                    "DELETE", f"{dbs_path}{d['id']}", {"confirm_name": d["name"]}))
        # Database deletion is asynchronous; the infrastructure refuses deletion until it is done.
        deadline = time.time() + PROVISION_TIMEOUT
        while [d for d in as_list(c.call("GET", dbs_path)) if d.get("status") != "DELETED"] and time.time() < deadline:
            time.sleep(3)
        if step(f"delete infrastructure {infra['name']}",
                lambda i=infra: delete_infrastructure(c, i['id'])):
            log(f"ok    purged {infra['name']}")


def main():
    c = Client(os.environ["DEMO_ACCESS_TOKEN"], os.environ["DEMO_REFRESH_TOKEN"])
    org_id = step("organization", lambda: use_org(c))
    if org_id is None:
        return 1
    if os.environ.get("DEMO_PURGE") == "1":
        purge(c)
        return 1 if failures else 0

    providers, caps = offered(c)
    if not caps.get("demo_mode", True):
        log("FAIL  this stack is not in demo mode (capabilities.demo_mode is false); refusing to seed")
        return 1
    for plan in PLAN:
        choices = providers.get(plan["provider"])
        if choices is None:
            log(f"skip  {plan['provider']}: this build does not offer it yet")
            continue
        compute = next((x for x in plan["compute"] if x in choices), None)
        if compute is None:
            log(f"skip  {plan['provider']}: none of {plan['compute']} offered ({choices})")
            continue
        infra = step(f"{plan['name']} infrastructure", lambda p=plan, k=compute: ensure_infra(c, p, org_id, k))
        if infra is None:
            continue
        if step(f"{plan['name']} provisioning", lambda i=infra, p=plan: wait_active(c, i["id"], p["name"])) is None:
            continue
        for spec in plan["databases"]:
            spec = database_spec(caps, plan["provider"], spec)
            step(f"{plan['name']}/{spec['name']}", lambda i=infra, p=plan, s=spec: ensure_database(c, i["id"], p["name"], s))
        for spec in plan["apps"]:
            step(f"{plan['name']}/{spec['name']}", lambda i=infra, p=plan, s=spec: ensure_app(c, i["id"], p["name"], s))

    print("DEMO_SESSION " + json.dumps({"access_token": c.access, "refresh_token": c.refresh}), flush=True)
    if failures:
        log(f"seed finished with {len(failures)} failure(s):")
        for f in failures:
            log(f"  - {f}")
        return 1
    log("seed OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
