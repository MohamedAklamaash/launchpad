"""API driver for floci/e2e-inaccount.sh. Runs inside the gateway container (stdlib only) and
talks to Launchpad's public API exactly as the dashboard does. One subcommand per step; each
prints one JSON line (never a token) and exits non-zero when the step fails.

  E2E_TOKEN=<access token> python - <subcommand> [args] < this file
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

API = os.environ.get("E2E_API", "http://localhost:8000/api")
TOKEN = os.environ.get("E2E_TOKEN", "")
WAIT = int(os.environ.get("E2E_WAIT_SECONDS", "1500"))


class ApiError(Exception):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status = status


class _KeepMethod(urllib.request.HTTPRedirectHandler):
    """Follow the gateway's 307/308 trailing-slash redirects with the same method and body."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if code not in (307, 308):
            return super().redirect_request(req, fp, code, msg, headers, newurl)
        new = urllib.request.Request(newurl, data=req.data, method=req.get_method())
        for key, value in req.header_items():
            new.add_header(key, value)
        return new


_opener = urllib.request.build_opener(_KeepMethod)


def call(method, path, body=None, auth=True):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(f"{API}{path}", data=data, method=method)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if auth:
        req.add_header("Authorization", f"Bearer {TOKEN}")
    try:
        with _opener.open(req, timeout=60) as resp:
            raw = resp.read().decode()
            return json.loads(raw) if raw.strip() else None
    except urllib.error.HTTPError as e:
        raise ApiError(e.code, e.read().decode(errors="replace")) from None


def as_list(payload):
    if isinstance(payload, list):
        return payload
    for key in ("results", "data", "items", "applications", "deployments", "infrastructures"):
        if isinstance(payload, dict) and isinstance(payload.get(key), list):
            return payload[key]
    return []


def out(**fields):
    print(json.dumps(fields))


def create_infra(name, account, region, compute):
    body = {"name": name, "cloud_provider": "aws", "compute_type": compute, "region": region,
            "max_cpu": 8, "max_memory": 16, "code": account}
    deadline = time.time() + 120
    while True:
        try:
            infra = call("POST", "/infrastructures/", body)
            break
        except ApiError as e:
            # 403 until the org events land; 400 "User Synchronization Required" until the user's.
            pending = e.status == 403 or (e.status == 400 and "Synchronization" in str(e))
            if not pending or time.time() > deadline:
                raise
            time.sleep(3)
    # The onboarding values the dashboard renders into the script command; the shell exports them.
    print(json.dumps({
        "infra_id": infra["id"], "onboarding_token": infra["onboarding_token"],
        "platform_account_id": infra.get("platform_account_id"), "platform_user": infra.get("platform_user"),
        "policy_version": infra.get("current_policy_version"), "trust_mode": infra.get("trust_mode"),
    }))


def wait_provisioned(infra_id):
    deadline = time.time() + WAIT
    state = "?"
    while time.time() < deadline:
        logs = call("GET", f"/infrastructures/{infra_id}/logs/") or {}
        state = logs.get("status", "?")
        if state == "ACTIVE":
            infra = call("GET", f"/infrastructures/{infra_id}/") or {}
            return out(status=state, policy_version=infra.get("policy_version"))
        if state == "ERROR":
            break
        time.sleep(10)
    out(status=state, error=(logs.get("error_message") or "")[:500])
    sys.exit(1)


def create_app(infra_id, name, repo, branch, context, port):
    app = call("POST", "/applications/", {
        "name": name, "infrastructure_id": infra_id, "project_remote_url": repo, "project_branch": branch,
        "build_context": context, "dockerfile_path": f"{context}/Dockerfile" if context else "Dockerfile",
        "port": int(port), "alloted_cpu": 0.5, "alloted_memory": 1, "envs": {},
    })
    out(app_id=app["id"])


def deployments(app_id):
    return as_list(call("GET", f"/applications/{app_id}/deployments/"))


def wait_deploy(app_id, before):
    """Waits for one more successful deployment, or for the app to fail."""
    before = int(before)
    deadline = time.time() + WAIT
    status = "?"
    while time.time() < deadline:
        deps = deployments(app_id)
        app = call("GET", f"/applications/{app_id}/") or {}
        status = app.get("status")
        if len(deps) > before and status == "ACTIVE":
            latest = deps[0]
            return out(status=status, deployments=len(deps), deployment_id=latest.get("id"),
                       image_tag=latest.get("image_tag"), has_build_logs=latest.get("has_build_logs"),
                       deployment_url=app.get("deployment_url"))
        if status == "FAILED":
            break
        time.sleep(10)
    out(status=status, error=(app.get("error_message") or "")[:800])
    sys.exit(1)


def wait_first_deploy(app_id):
    """Creating an app queues its first deploy; wait for it rather than queue another."""
    wait_deploy(app_id, 0)


def retry_in_progress(method, path):
    """A deploy may still hold the app's lock; 409 'in progress' is retried for a while."""
    deadline = time.time() + 300
    while True:
        try:
            return call(method, path)
        except ApiError as e:
            if e.status != 409 or time.time() > deadline:
                raise
            time.sleep(10)


def deploy(app_id):
    before = len(deployments(app_id))
    call("POST", f"/applications/{app_id}/deploy/")
    wait_deploy(app_id, before)


def build_logs(app_id):
    deps = deployments(app_id)
    if not deps:
        out(events=0, error="no deployment")
        sys.exit(1)
    page = call("GET", f"/applications/{app_id}/deployments/{deps[0]['id']}/build-logs/") or {}
    events = page.get("events") or []
    out(events=len(events), containers=sorted({e.get("container") for e in events}),
        sample=[e.get("message", "")[:120] for e in events[-3:]])


def rollback(app_id):
    deps = deployments(app_id)
    if len(deps) < 2:
        out(error=f"need two deployments, have {len(deps)}")
        sys.exit(1)
    target = deps[-1]
    before = len(deps)
    retry_in_progress("POST", f"/applications/{app_id}/deployments/{target['id']}/rollback/")
    deadline = time.time() + WAIT
    while time.time() < deadline:
        app = call("GET", f"/applications/{app_id}/") or {}
        if app.get("status") == "ACTIVE" and len(deployments(app_id)) > before:
            return out(status="ACTIVE", rolled_back_to=target.get("id"))
        if app.get("status") == "FAILED":
            out(status="FAILED", error=(app.get("error_message") or "")[:800])
            sys.exit(1)
        time.sleep(10)
    out(status="timeout")
    sys.exit(1)


def delete_app(app_id):
    retry_in_progress("DELETE", f"/applications/{app_id}/")
    out(deleted=app_id)


def destroy(infra_id):
    call("DELETE", f"/infrastructures/{infra_id}/")
    deadline = time.time() + WAIT
    while time.time() < deadline:
        try:
            state = (call("GET", f"/infrastructures/{infra_id}/logs/") or {}).get("status")
        except ApiError as e:
            if e.status == 404:
                return out(status="gone")
            raise
        if state in ("DESTROYED",):
            return out(status=state)
        if state == "ERROR":
            out(status=state)
            sys.exit(1)
        time.sleep(10)
    out(status="timeout")
    sys.exit(1)


COMMANDS = {
    "create-infra": create_infra, "wait-provisioned": wait_provisioned, "create-app": create_app,
    "deploy": deploy, "wait-first-deploy": wait_first_deploy, "build-logs": build_logs, "rollback": rollback,
    "delete-app": delete_app, "destroy": destroy,
}

if __name__ == "__main__":
    cmd, *args = sys.argv[1:]
    try:
        COMMANDS[cmd](*args)
    except ApiError as e:
        out(error=str(e))
        sys.exit(1)
