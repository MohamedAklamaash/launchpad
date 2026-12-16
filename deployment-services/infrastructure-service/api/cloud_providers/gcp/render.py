"""GCP renderings of policy.json: the script's policy region, the doc's permission section and
the /security summary. Called by cloud_policy_generate.py. Stdlib only."""

import json
from pathlib import Path

DOC = Path("docs/ONBOARDING_GCP.md")
PROJECT_SHOWN_AS = "PROJECT_ID"


def _shown(role: str, data) -> str:
    return role.replace(data.PROJECT_PLACEHOLDER, PROJECT_SHOWN_AS)


def _key(name: str) -> str:
    return name.upper()


def _rows(data, render) -> dict:
    raw = data.load()
    deployer_roles = render.scoped_rows(raw["deployer_project_roles"], raw["compute_type_deployer_roles"], "role")
    for row in deployer_roles:
        row["role"] = _shown(row["role"], data)
    return {
        "apis": [{"api": e["api"], "why": e["why"]} for e in raw["apis"]],
        "deployer_roles": deployer_roles,
        "runtime_roles": render.scoped_rows(raw["runtime_project_roles"], raw["compute_type_runtime_roles"], "role"),
        "act_as": [{"role": e["role"], "why": e["why"]} for e in raw["deployer_roles_on_runtime_sa"]],
        "discovery": render.discovery_rows(raw.get("discovery")),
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
        f'BUILDER_SA_ID="{accounts["builder"]["id"]}"',
        f'BUILDER_SA_NAME="{accounts["builder"]["display_name"]}"',
        f'BUILDER_PROJECT_ROLES="{" ".join(data.build_roles("builder_project_roles"))}"',
        f'DEPLOYER_ROLES_ON_BUILDER_SA="{" ".join(data.build_roles("deployer_roles_on_builder_sa"))}"',
        f'BUILD_BUCKET_PREFIX="{raw["build"]["source_bucket_prefix"]}"',
        f'BUILD_BUCKET_HASH_LENGTH={raw["build"]["source_bucket_hash_length"]}',
        f'BUILD_BUCKET_LIFECYCLE_DAYS={raw["build"]["source_bucket_lifecycle_days"]}',
        f'DEPLOYER_BUILD_BUCKET_ROLES="{" ".join(data.build_roles("deployer_source_bucket_roles"))}"',
        f'BUILDER_BUILD_BUCKET_ROLES="{" ".join(data.build_roles("builder_source_bucket_roles"))}"',
        f'REQUIRED_APIS="{" ".join(data.apis())}"',
        f'DEPLOYER_ROLES_ON_RUNTIME_SA="{" ".join(data.deployer_roles_on_runtime_sa())}"',
        f'COMPUTE_TYPES="{" ".join(data.COMPUTE_TYPES)}"',
        f'WIF_POOL_ID="{raw["web_identity_trust"]["pool_id"]}"',
        f'WIF_POOL_DISPLAY_NAME="{raw["web_identity_trust"]["pool_display_name"]}"',
        f'WIF_PROVIDER_PREFIX="{raw["web_identity_trust"]["provider_prefix"]}"',
        f'WIF_PROVIDER_HASH_LENGTH={raw["web_identity_trust"]["provider_hash_length"]}',
        f'WIF_SUBJECT_PREFIX="{raw["web_identity_trust"]["subject_prefix"]}"',
        f'WIF_ATTRIBUTE_MAPPING="{raw["web_identity_trust"]["attribute_mapping"]}"',
        f'STATE_BUCKET_PREFIX="{raw["web_identity_trust"]["state_bucket_prefix"]}"',
        f'STATE_BUCKET_HASH_LENGTH={raw["web_identity_trust"]["state_bucket_hash_length"]}',
        f'STATE_BUCKET_ROLES="{" ".join(data.state_bucket_roles())}"',
        f'PROJECT_PLACEHOLDER="{data.PROJECT_PLACEHOLDER}"',
        f'CUSTOM_ROLES="{" ".join(sorted(data.all_custom_roles()))}"',
        'CONDITIONED_ROLES="' + " ".join(dict.fromkeys(
            f"{role}={name}"
            for compute_type in data.COMPUTE_TYPES
            for role, condition in sorted(data.deployer_role_conditions(compute_type).items())
            for name, known in data.all_conditions().items() if known == condition
        )) + '"',
    ]
    per_compute = []
    for role_id, spec in sorted(data.all_custom_roles().items()):
        key = _key(role_id)
        per_compute.append(f'CUSTOM_ROLE_{key}_TITLE="{spec["title"]}"')
        per_compute.append(f'CUSTOM_ROLE_{key}_DESCRIPTION="{spec["description"]}"')
        per_compute.append(f'CUSTOM_ROLE_{key}_PERMISSIONS="{",".join(sorted(spec["permissions"]))}"')
    for name, condition in sorted(data.all_conditions().items()):
        body = json.dumps({k: condition[k] for k in ("title", "description", "expression")}, indent=2)
        per_compute.extend([f"CONDITION_{_key(name)}=$(cat <<'JSON'", body, "JSON", ")"])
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
        *_custom_role_section(data, render),
        "**Granted to `launchpad-deployer` on the `launchpad-runtime` service account only**",
        "",
        *render.md_bullets([f"`{e['role']}`: {e['why']}" for e in rows["act_as"]]),
        "",
        "**Roles granted to `launchpad-runtime`** (the identity your apps run as)",
        "",
        render.md_table(rows["runtime_roles"], "role", "Role", compute_labels),
        "",
        *render.md_discovery_section(rows["discovery"], "role", "Role"),
        "**What Launchpad cannot do**",
        "",
        *render.md_bullets(rows["cannot"]),
    ])


def _custom_role_section(data, render) -> list[str]:
    lines = []
    conditions = data.all_conditions()
    for role_id, spec in sorted(data.all_custom_roles().items()):
        bound = [e for entries in data.load()["compute_type_deployer_roles"].values() for e in entries
                 if data.custom_role_id(e["role"]) == role_id and "condition" in e]
        lines += [f"**Custom role `{role_id}`** ({render.md_cell(spec['title'])}): {spec['description']}", ""]
        lines += render.md_bullets([f"`{permission}`" for permission in sorted(spec["permissions"])])
        for entry in bound:
            condition = conditions[entry["condition"]]
            lines += ["", f"Bound with the IAM condition `{condition['title']}`: {condition['description']}", "",
                      "```", condition["expression"], "```"]
        lines.append("")
    return lines


def summary(data, render) -> dict:
    rows = _rows(data, render)
    return {
        "version": data.current_version(),
        "apis": rows["apis"],
        "deployerRoles": render.summary_rows(rows["deployer_roles"], "role"),
        "runtimeRoles": render.summary_rows(rows["runtime_roles"], "role"),
        "actAsOnlyOn": f'{data.service_account_ids()["runtime"]} and {data.service_account_ids()["builder"]}',
        "discovery": rows["discovery"],
        "cannot": rows["cannot"],
    }
