"""Kubernetes renderings of policy.json: the script's RBAC region, the doc's permission section
and the /security summary. Called by cloud_policy_generate.py. Stdlib only."""

import json
from pathlib import Path

DOC = Path("docs/ONBOARDING_KUBERNETES.md")


def script_region(data, render) -> str:
    names = data.names()
    rules = "\n".join(
        f"- apiGroups: {json.dumps(rule['apiGroups'])}\n"
        f"  resources: {json.dumps(rule['resources'])}\n"
        f"  verbs: {json.dumps(rule['verbs'])}"
        + (f"\n  resourceNames: {json.dumps(rule['resourceNames'])}" if rule.get("resourceNames") else "")
        for rule in data.rules()
    )
    return "\n".join([
        f"POLICY_VERSION={data.current_version()}",
        f'DEFAULT_NAMESPACE="{names["default_namespace"]}"',
        f'SERVICE_ACCOUNT="{names["service_account"]}"',
        f'ROLE_NAME="{names["role"]}"',
        f'TOKEN_SECRET="{names["token_secret"]}"',
        f'PULL_SECRET="{names["pull_secret"]}"',
        "ROLE_RULES=$(cat <<'RULES'",
        rules,
        "RULES",
        ")",
    ])


def _rows(data) -> list[dict]:
    return [
        {
            "group": rule["api_group"] or "core",
            "resources": sorted(rule["resources"]),
            "verbs": sorted(rule["verbs"]),
            "names": sorted(rule.get("resource_names", [])),
            "why": rule["why"],
        }
        for rule in data.load()["rules"]
    ]


def _only(row) -> str:
    return f" (only {', '.join(f'`{n}`' for n in row['names'])})" if row["names"] else ""


def doc_region(data, render, compute_labels: dict[str, str]) -> str:
    names = data.names()
    table = ["| API group | Resources | Verbs | Why |", "|---|---|---|---|"] + [
        f"| `{row['group']}` | {', '.join(f'`{r}`' for r in row['resources'])}{_only(row)} | "
        f"{', '.join(row['verbs'])} | {render.md_cell(row['why'])} |"
        for row in _rows(data)
    ]
    return "\n".join([
        f"Policy version **{data.current_version()}**.",
        "",
        (f"**Role `{names['role']}` bound to ServiceAccount `{names['service_account']}`** "
         f"(namespace scope only; default namespace `{names['default_namespace']}`)"),
        "",
        *table,
        "",
        "**What Launchpad cannot do**",
        "",
        *render.md_bullets(data.load()["cannot"]),
    ])


def summary(data, render) -> dict:
    return {
        "version": data.current_version(),
        "serviceAccount": data.names()["service_account"],
        "rules": _rows(data),
        "cannot": data.load()["cannot"],
    }
