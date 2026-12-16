"""GCP renderings of policy.json: the script's policy region, the doc's permission section and
the /security summary. Called by cloud_policy_generate.py. Stdlib only."""

from pathlib import Path

DOC = Path("docs/ONBOARDING_GCP.md")


def _rows(data, render) -> dict:
    raw = data.load()
    return {
        "apis": [{"api": e["api"], "why": e["why"]} for e in raw["apis"]],
        "deployer_roles": render.scoped_rows(raw["deployer_project_roles"], raw["compute_type_deployer_roles"], "role"),
        "runtime_roles": render.scoped_rows(raw["runtime_project_roles"], raw["compute_type_runtime_roles"], "role"),
        "act_as": [{"role": e["role"], "why": e["why"]} for e in raw["deployer_roles_on_runtime_sa"]],
        "cannot": raw["cannot"],
    }


def script_region(data, render) -> str:
    raw = data.load()
    accounts = raw["service_accounts"]
    lines = [
        f"POLICY_VERSION={data.current_version()}",
        f'DEPLOYER_SA_ID="{accounts["deployer"]["id"]}"',
        f'DEPLOYER_SA_NAME="{accounts["deployer"]["display_name"]}"',
        f'RUNTIME_SA_ID="{accounts["runtime"]["id"]}"',
        f'RUNTIME_SA_NAME="{accounts["runtime"]["display_name"]}"',
        f'REQUIRED_APIS="{" ".join(data.apis())}"',
        f'DEPLOYER_ROLES_ON_RUNTIME_SA="{" ".join(data.deployer_roles_on_runtime_sa())}"',
        f'COMPUTE_TYPES="{" ".join(data.COMPUTE_TYPES)}"',
    ]
    per_compute = []
    for compute_type in data.COMPUTE_TYPES:
        key = compute_type.upper()
        per_compute.append(f'DEPLOYER_ROLES_{key}="{" ".join(data.deployer_project_roles(compute_type))}"')
        per_compute.append(f'COMPUTE_ROLES_{key}="{" ".join(data.compute_deployer_roles(compute_type))}"')
        per_compute.append(f'RUNTIME_ROLES_{key}="{" ".join(data.runtime_project_roles(compute_type))}"')
    return "\n".join(lines + render.shell_by_name_block(per_compute))


def doc_region(data, render, compute_labels: dict[str, str]) -> str:
    rows = _rows(data, render)
    apis = ["| API | Why |", "|---|---|"] + [f"| `{e['api']}` | {render.md_cell(e['why'])} |" for e in rows["apis"]]
    return "\n".join([
        f"Policy version **{data.current_version()}**.",
        "",
        "**APIs the script enables**",
        "",
        *apis,
        "",
        "**Roles granted to `launchpad-deployer`** (project scope; this is the identity Launchpad uses)",
        "",
        render.md_table(rows["deployer_roles"], "role", "Role", compute_labels),
        "",
        "**Granted to `launchpad-deployer` on the `launchpad-runtime` service account only**",
        "",
        *render.md_bullets([f"`{e['role']}`: {e['why']}" for e in rows["act_as"]]),
        "",
        "**Roles granted to `launchpad-runtime`** (the identity your apps run as)",
        "",
        render.md_table(rows["runtime_roles"], "role", "Role", compute_labels),
        "",
        "**What Launchpad cannot do**",
        "",
        *render.md_bullets(rows["cannot"]),
    ])


def summary(data, render) -> dict:
    rows = _rows(data, render)
    return {
        "version": data.current_version(),
        "apis": rows["apis"],
        "deployerRoles": render.summary_rows(rows["deployer_roles"], "role"),
        "runtimeRoles": render.summary_rows(rows["runtime_roles"], "role"),
        "actAsOnlyOn": data.service_account_ids()["runtime"],
        "cannot": rows["cannot"],
    }
