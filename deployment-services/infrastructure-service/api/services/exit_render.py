"""Exit export and evidence pack for every provider that declares a TerraformLayout (GCP, Azure).

Provider-neutral: what differs per cloud comes from the adapter (exit_context, terraform_*),
the provider's policy data (policy.json) and its exit data (exit.json, next to policy.json).
AWS keeps its own reference implementation in exit_export.py / evidence_pack.py.
"""
import json
from pathlib import Path

from api.models.database import Database
from api.models.infrastructure import Infrastructure
from django.conf import settings
from django.utils import timezone

BETA = (
    "{label} support is in Beta (live and real-capable, not yet verified on a real account): Launchpad has never run its {label} Terraform against a real "
    "account; CI only runs `terraform validate` on it."
)
DEMO = (
    "**This infrastructure was created on a demo deployment.** Nothing listed below exists in a real "
    "{label} account: every name, address and id was simulated."
)
NO_DRIFT = (
    "Live drift is not checked for {label} yet: this pack compares nothing against your account and "
    "makes no claim about what the account currently grants."
)


def exit_data(adapter, infra=None) -> dict:
    module = adapter.policy_module()
    name = adapter.exit_template(infra) if infra is not None else "exit.json"
    return json.loads((Path(module.__file__).resolve().parent / name).read_text())


def fill(template: str, context: dict) -> str:
    return template.format(**context)


def _context(adapter, infra) -> dict:
    identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
    return {
        "label": adapter.label, "infra_id": str(infra.id), "code": infra.code or "", "region": infra.region or "",
        "compute_type": infra.compute_type, **{k: str(v) for k, v in identity.items()},
        **adapter.exit_context(infra),
    }


def _value(value) -> str:
    return f"`{value}`" if value else "unknown"


def _live_databases(infra):
    from api.services.terraform_worker import TerraformWorker

    return list(TerraformWorker._live_dbs_for_infra(str(infra.id)))


def _siblings(adapter, infra) -> int:
    scope = adapter.access_scope(infra)
    rows = Infrastructure.objects.filter(cloud_provider=infra.cloud_provider, code=infra.code, exited_at__isnull=True)
    return sum(1 for row in rows.exclude(id=infra.id) if adapter.access_scope(row) == scope)


def _terraform(adapter, infra) -> tuple[dict, list[str]]:
    files, notes = {}, []
    try:
        context = adapter.terraform_context(infra)
        files["terraform/main.tf"] = adapter.render_terraform(infra, _live_databases(infra))
    except (ValueError, KeyError) as e:
        notes.append(f"`terraform/main.tf` could not be rendered for this infrastructure: {e}")
        return files, notes
    backend = {key: str(value).format(**context) for key, value in adapter.terraform_layout.backend.items()}
    files["terraform/backend.hcl"] = "".join(
        f"{key} = {'true' if value == 'True' else json.dumps(value)}\n" for key, value in backend.items())
    modules = adapter.terraform_layout.modules_dir / "modules"
    for module in sorted(p for p in modules.iterdir() if p.is_dir() and not p.is_symlink()):
        for path in sorted(module.rglob("*.tf")):
            if path.is_file() and not path.is_symlink():
                files[f"terraform/modules/{module.name}/{path.relative_to(module)}"] = path.read_text()
    notes.append("State backend (`terraform/backend.hcl`): " + ", ".join(f"{k} `{v}`" for k, v in backend.items()))
    return files, notes


def _app_files(inventory) -> dict:
    files = {}
    names = {"k8s_manifest_json": "k8s-manifest.json", "container_spec_json": "container-spec.json",
             "task_definition_json": "task-definition.json"}
    for app in inventory.get("apps", []):
        for key, name in names.items():
            if app.get(key):
                files[f"apps/{app['id']}/{name}"] = app[key]
    return files


def _build_env(inventory) -> str:
    lines = []
    for app in inventory.get("apps", []):
        lines += [f"# {app['name']}", f"REPO_URL={app['repo_url']}", f"BRANCH={app['branch']}",
                  f"APP_NAME={app['slug']}", f"DOCKERFILE_PATH={app.get('dockerfile_path') or 'Dockerfile'}",
                  f"BUILD_CONTEXT={app.get('build_context') or ''}", "GITHUB_TOKEN=<redacted>", ""]
    return "\n".join(lines)


def _readme(adapter, infra, environment, inventory, data, context, terraform_notes, app_files) -> str:
    label = adapter.label
    lines = [f"# Launchpad exit export: infrastructure {infra.id}", ""]
    if infra.is_mock:
        lines += [fill(DEMO, context), ""]
    lines += [
        fill(data["intro"], context), "", fill(BETA, context), "",
        "## What Launchpad created", "",
        f"- {label} {fill(data['account'], context)}, region `{infra.region or 'unknown'}`, compute `{infra.compute_type}`",
        "",
        "### By the onboarding script", "",
        *[f"- {fill(line, context)}" for line in data["created_by_script"]], "",
        "### By provisioning (Terraform)", "",
        f"- Network: {_value(environment and environment.vpc_id)}",
        f"- Cluster or runtime environment: {_value(environment and environment.cluster_arn)}",
        f"- Image registry: {_value(environment and environment.ecr_repository_url)}",
        f"- Public endpoint: {_value(environment and environment.alb_dns)}",
    ]
    databases = Database.objects.filter(environment=environment).exclude(status="DELETED") if environment else []
    for db in databases:
        lines.append(f"- Database `{db.name}` ({db.engine} {db.engine_version}, {db.status}): host "
                     f"{_value(db.host)}, credentials in {_value(db.secret_arn)}")
    lines += ["", "### Applications", ""]
    for app in inventory.get("apps", []):
        files = [path for path in app_files if path.startswith(f"apps/{app['id']}/")]
        lines += [f"#### {app['name']} (`{app['id']}`)", f"- Repository: {app['repo_url']} (branch `{app['branch']}`)",
                  *[f"- Spec: `{path}` (every env value redacted)" for path in files], ""]
    if not inventory.get("apps"):
        lines += ["- No applications.", ""]
    lines += ["## Terraform", "",
              "`terraform/` holds the configuration Launchpad applies for this infrastructure and the modules it uses.",
              *[f"- {note}" for note in terraform_notes], "",
              "## Build", "",
              ("Images are built in your account by the infrastructure's CodeBuild project (`terraform/modules/build`, "
               "with its buildspec). `build/env.example` lists "
               "each app's repository, branch, Dockerfile path and build context; `GITHUB_TOKEN` is always "
               "`<redacted>`."), "",
              "## GitHub webhooks", "",
              "Remove these from each repository's Settings, Webhooks; they point at Launchpad:", ""]
    hooks = [a for a in inventory.get("apps", []) if a.get("webhook_url")]
    lines += [f"- **{a['name']}** (`{a['repo_url']}`): `{a['webhook_url']}`" for a in hooks] or [
        "- No application on this infrastructure has an active webhook."]
    suffix = getattr(settings, "RESERVED_DOMAIN_SUFFIX", "launchpad.app")
    lines += ["", "## DNS", "",
              (f"Platform hostnames under `{infra.dns_label or '<unset>'}.{suffix}` stop resolving once you complete "
               "the exit action or delete the infrastructure. Point production traffic at your own domain first."),
              "", "## Revocation", "", "See REVOCATION.md.", ""]
    return "\n".join(lines)


def _revocation(adapter, infra, data, context) -> str:
    lines = ["# Revoking Launchpad's access", "", fill(data["access_model"], context), ""]
    siblings = _siblings(adapter, infra)
    if siblings:
        lines += [f"**{siblings} other Launchpad infrastructure(s) share this access.** "
                  + fill(data["shared_access"], context), ""]
    for number, step in enumerate(data["revocation_steps"], start=1):
        lines += [f"## Step {number}: {fill(step['title'], context)}", ""]
        if step.get("commands"):
            lines += ["```", *[fill(c, context) for c in step["commands"]], "```", ""]
        if step.get("note"):
            lines += [fill(step["note"], context), ""]
    lines += [fill(data["keeps_running"], context), ""]
    return "\n".join(lines)


def exit_files(adapter, infra, environment, inventory) -> dict:
    data, context = exit_data(adapter, infra), _context(adapter, infra)
    terraform_files, terraform_notes = _terraform(adapter, infra)
    app_files = _app_files(inventory)
    return {
        "README.md": _readme(adapter, infra, environment, inventory, data, context, terraform_notes, app_files),
        "REVOCATION.md": _revocation(adapter, infra, data, context),
        **terraform_files,
        "build/env.example": _build_env(inventory),
        **app_files,
    }


def _modules(adapter, compute_type) -> dict:
    layout = adapter.terraform_layout
    present = {p.name for p in (layout.modules_dir / "modules").iterdir() if p.is_dir()}
    compute = set(layout.roles.values()) | {layout.compute[compute_type]}
    databases = set(layout.databases.values())
    referenced = set(layout.roles.values()) | set(layout.compute.values()) | databases
    return {"applied_for_compute_type": sorted(compute), "applied_per_managed_database": sorted(databases),
            "never_instantiated": sorted(present - referenced)}


def evidence_files(adapter, infra) -> dict:
    data, context = exit_data(adapter, infra), _context(adapter, infra)
    policy = adapter.policy_module()
    data_doc = policy.load()
    compute_type = infra.compute_type
    modules = _modules(adapter, compute_type)
    manifest = {
        "infrastructure_id": str(infra.id), "cloud_provider": infra.cloud_provider, "compute_type": compute_type,
        "is_mock": infra.is_mock, "generated_at": timezone.now().isoformat(),
        "policy_version": {
            "current": adapter.current_policy_version(), "applied": infra.policy_version,
            "required_for_compute_type": adapter.required_policy_version(compute_type),
            "refresh_required": infra.policy_refresh_required(),
        },
        "terraform_modules": modules,
    }
    drift = {"available": False, "reason": "live_drift_not_implemented", "note": fill(NO_DRIFT, context)}
    version = manifest["policy_version"]
    applied = version["applied"]
    lines = [f"# Compliance evidence pack: infrastructure {infra.id}", ""]
    if infra.is_mock:
        lines += [fill(DEMO, context), ""]
    lines += [
        (f"Generated {manifest['generated_at']} from Launchpad's {adapter.label} policy source of truth "
         "(policy.json) and this infrastructure's own record. See `manifest.json` for the raw values."), "",
        fill(BETA, context), "",
        "## Policy version", "",
        f"- Current published version: v{version['current']}",
        f"- Version required for compute_type `{compute_type}`: v{version['required_for_compute_type']}",
        f"- Version this infrastructure last reported applying: {'v' + str(applied) if applied else 'never recorded'}",
        f"- Refresh required: {version['refresh_required']}", "",
        "## What Launchpad can do in your account", "",
        *[f"- {note}" for note in data_doc.get("notes", [])], "",
        "See `policy.expected.json` for the exact grants.", "",
        "## What Launchpad cannot do", "",
        *[f"- {line}" for line in data_doc.get("cannot", [])], "",
        "## How access is bound to this infrastructure", "",
        fill(data["binding"], context), "",
        "## Live drift", "", drift["note"], "",
        "## Honest limitations", "",
        *[f"- {fill(line, context)}" for line in data["limitations"]], "",
        "## Terraform modules", "",
        "- Applied for compute_type `" + compute_type + "`: " + ", ".join(f"`{m}`" for m in modules[
            "applied_for_compute_type"]),
        "- Applied only while a managed database of that engine exists: " + ", ".join(
            f"`{m}`" for m in modules["applied_per_managed_database"]),
        "- Never instantiated: " + (", ".join(f"`{m}`" for m in modules["never_instantiated"]) or "none"), "",
    ]
    return {
        "EVIDENCE.md": "\n".join(lines),
        "manifest.json": json.dumps(manifest, indent=2),
        "policy.expected.json": policy.document_json(compute_type),
        "binding.json": json.dumps({"provider_identity": infra.provider_identity or {},
                                    "binding": fill(data["binding"], context)}, indent=2),
        "drift.json": json.dumps(drift, indent=2),
    }
