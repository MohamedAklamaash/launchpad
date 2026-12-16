"""Azure renderings of policy.json: the script's policy region, the doc's permission section and
the /security summary. Called by cloud_policy_generate.py. Stdlib only."""

from pathlib import Path

DOC = Path("docs/ONBOARDING_AZURE.md")


def _resource_providers(actions: list[str]) -> list[str]:
    return sorted({a.split("/")[0] for a in actions if a.startswith("Microsoft.")} - {"Microsoft.Resources", "Microsoft.Authorization"})


def _rows(data, render) -> dict:
    raw = data.load()
    return {
        "actions": render.scoped_rows(raw["actions"], raw["compute_type_actions"], "action"),
        "discovery": render.discovery_rows(raw.get("discovery")),
        "cannot": raw["cannot"],
    }


def script_region(data, render) -> str:
    lines = [
        f"POLICY_VERSION={data.current_version()}",
        f'ROLE_NAME_PREFIX="{data.role_name_prefix()}"',
        f'ROLE_DESCRIPTION="{data.load()["description"]}"',
        f'COMPUTE_TYPES="{" ".join(data.COMPUTE_TYPES)}"',
        f'FEDERATED_AUDIENCE="{data.web_identity_trust()["audience"]}"',
        f'FEDERATED_SUBJECT_PREFIX="{data.web_identity_trust()["subject_prefix"]}"',
        f'FEDERATED_CREDENTIAL_PREFIX="{data.web_identity_trust()["credential_name_prefix"]}"',
        f"ROLE_ASSIGNMENT_CONDITION=\"{data.role_assignment_condition()}\"",
    ]
    per_compute = []
    for compute_type in data.COMPUTE_TYPES:
        key = compute_type.upper()
        per_compute.append(f'RESOURCE_PROVIDERS_{key}="{" ".join(_resource_providers(data.actions(compute_type)))}"')
        per_compute.append(f'ACTIONS_{key}="{" ".join(data.actions(compute_type))}"')
        per_compute.append(f'COMPUTE_ACTIONS_{key}="{" ".join(data.compute_actions(compute_type))}"')
        per_compute.append(f'DATA_ACTIONS_{key}="{" ".join(data.data_actions(compute_type))}"')
    return "\n".join(lines + render.shell_by_name_block(per_compute))


def doc_region(data, render, compute_labels: dict[str, str]) -> str:
    rows = _rows(data, render)
    return "\n".join([
        (f"Policy version **{data.current_version()}**. Custom role `{data.role_name_prefix()} <resource group> "
         "<subscription prefix>`, assignable only to the resource group you connect."),
        "",
        render.md_table(rows["actions"], "action", "Action", compute_labels),
        "",
        "**Data actions** (Entra ID data plane, same scope): "
        + ", ".join(f"`{a}`" for a in sorted({e["action"] for e in data.load().get("data_actions", [])}
                                             | {e["action"] for v in data.load().get("compute_type_data_actions", {}).values() for e in v})),
        "",
        "**Role assignments it can make:** only "
        + " and ".join(f"{r['name']} (`{r['id']}`)" for r in data.assignable_roles())
        + ", enforced by this condition on Launchpad's own role assignment:",
        "",
        "```",
        data.role_assignment_condition(),
        "```",
        "",
        *render.md_discovery_section(rows["discovery"], "action", "Action"),
        "**What Launchpad cannot do**",
        "",
        *render.md_bullets(rows["cannot"]),
    ])


def summary(data, render) -> dict:
    rows = _rows(data, render)
    return {
        "version": data.current_version(),
        "scope": "one resource group",
        "actions": render.summary_rows(rows["actions"], "action"),
        "discovery": rows["discovery"],
        "cannot": rows["cannot"],
    }
