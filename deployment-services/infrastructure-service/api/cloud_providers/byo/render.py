"""Kubernetes renderings of policy.json: the script's RBAC region, the doc's permission section
and the /security summary. Called by cloud_policy_generate.py. Stdlib only."""

import json
from pathlib import Path

DOC = Path("docs/ONBOARDING_KUBERNETES.md")


def _yaml_rules(rules: list[dict]) -> str:
    return "\n".join(
        f"- apiGroups: {json.dumps(rule['apiGroups'])}\n"
        f"  resources: {json.dumps(rule['resources'])}\n"
        f"  verbs: {json.dumps(rule['verbs'])}"
        + (f"\n  resourceNames: {json.dumps(rule['resourceNames'])}" if rule.get("resourceNames") else "")
        for rule in rules
    )


def script_region(data, render) -> str:
    names = data.names()
    rules = _yaml_rules(data.rules())
    return "\n".join([
        f"POLICY_VERSION={data.current_version()}",
        f'DEFAULT_NAMESPACE="{names["default_namespace"]}"',
        f'SERVICE_ACCOUNT="{names["service_account"]}"',
        f'ROLE_NAME="{names["role"]}"',
        f'TOKEN_SECRET="{names["token_secret"]}"',
        f'PULL_SECRET="{names["pull_secret"]}"',
        f'CLUSTER_ROLE="{names["cluster_role"]}"',
        "ROLE_RULES=$(cat <<'RULES'",
        rules,
        "RULES",
        ")",
        "DISCOVERY_RULES=$(cat <<'RULES'",
        _yaml_rules(data.discovery_rules()),
        "RULES",
        ")",
        # The same rules as JSON: the in-cluster agent's allowlist (agent mode), written to its ConfigMap.
        "ROLE_RULES_JSON=$(cat <<'RULES_JSON'",
        json.dumps(data.rules(), separators=(",", ":")),
        "RULES_JSON",
        ")",
        "DISCOVERY_RULES_JSON=$(cat <<'RULES_JSON'",
        json.dumps(data.discovery_rules(), separators=(",", ":")),
        "RULES_JSON",
        ")",
    ])


def _rows(data, rules=None) -> list[dict]:
    return [
        {
            "group": rule["api_group"] or "core",
            "resources": sorted(rule["resources"]),
            "verbs": sorted(rule["verbs"]),
            "names": sorted(rule.get("resource_names", [])),
            "why": rule["why"],
        }
        for rule in (data.load()["rules"] if rules is None else rules)
    ]


def _rule_table(rows: list[dict], render) -> list[str]:
    return ["| API group | Resources | Verbs | Why |", "|---|---|---|---|"] + [
        f"| `{row['group']}` | {', '.join(f'`{r}`' for r in row['resources'])}{_only(row)} | "
        f"{', '.join(row['verbs'])} | {render.md_cell(row['why'])} |"
        for row in rows
    ]


def _only(row) -> str:
    return f" (only {', '.join(f'`{n}`' for n in row['names'])})" if row["names"] else ""


def doc_region(data, render, compute_labels: dict[str, str]) -> str:
    names = data.names()
    discovery = data.load()["discovery"]
    return "\n".join([
        f"Policy version **{data.current_version()}**.",
        "",
        (f"**Role `{names['role']}` bound to ServiceAccount `{names['service_account']}`** "
         f"(namespace scope only; default namespace `{names['default_namespace']}`)"),
        "",
        *_rule_table(_rows(data), render),
        "",
        (f"**Optional ClusterRole `{names['cluster_role']}`, bound to the same ServiceAccount only when you run the "
         "script with `--discovery`** (read only: get and list; `--no-discovery` removes it)"),
        "",
        *_rule_table(_rows(data, discovery["cluster_rules"]), render),
        "",
        *render.md_discovery_section(render.discovery_rows(discovery), "grant", "Grant"),
        "**What Launchpad cannot do**",
        "",
        *render.md_bullets(data.load()["cannot"]),
    ])


def summary(data, render) -> dict:
    return {
        "version": data.current_version(),
        "serviceAccount": data.names()["service_account"],
        "rules": _rows(data),
        "clusterRole": data.names()["cluster_role"],
        "discoveryRules": _rows(data, data.load()["discovery"]["cluster_rules"]),
        "discovery": render.discovery_rows(data.load()["discovery"]),
        "cannot": data.load()["cannot"],
    }
