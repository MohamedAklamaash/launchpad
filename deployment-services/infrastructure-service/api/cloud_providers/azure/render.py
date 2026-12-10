"""Azure renderings of policy.json: the script's policy region, the doc's permission section and
the /security summary. Called by cloud_policy_generate.py. Stdlib only."""

from pathlib import Path

DOC = Path("docs/ONBOARDING_AZURE.md")


def _resource_providers(actions: list[str]) -> list[str]:
    return sorted({a.split("/")[0] for a in actions if a.startswith("Microsoft.")} - {"Microsoft.Resources"})


def _rows(data, render) -> dict:
    raw = data.load()
    return {"actions": render.scoped_rows(raw["actions"], raw["compute_type_actions"], "action"), "cannot": raw["cannot"]}


def script_region(data, render) -> str:
    lines = [f"POLICY_VERSION={data.current_version()}", f'ROLE_NAME_PREFIX="{data.role_name_prefix()}"']
    for compute_type in data.COMPUTE_TYPES:
        key = compute_type.upper()
        lines.append(f'RESOURCE_PROVIDERS_{key}="{" ".join(_resource_providers(data.actions(compute_type)))}"')
        lines.extend([f"ROLE_DEFINITION_{key}=$(cat <<'JSON'", data.document_json(compute_type), "JSON", ")"])
    return "\n".join(lines)


def doc_region(data, render, compute_labels: dict[str, str]) -> str:
    rows = _rows(data, render)
    return "\n".join([
        (f"Policy version **{data.current_version()}**. Custom role `{data.role_name_prefix()} <resource group> "
         "<subscription prefix>`, assignable only to the resource group you connect."),
        "",
        render.md_table(rows["actions"], "action", "Action", compute_labels),
        "",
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
        "cannot": rows["cannot"],
    }
