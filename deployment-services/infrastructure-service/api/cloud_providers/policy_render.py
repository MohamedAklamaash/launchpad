"""Rendering helpers shared by every provider's render.py. Stdlib only."""

import json


def scoped_rows(base: list[dict], per_compute: dict, key: str) -> list[dict]:
    rows = [{key: entry[key], "why": entry["why"], "compute_types": []} for entry in base]
    for compute_type, entries in per_compute.items():
        rows.extend({key: entry[key], "why": entry["why"], "compute_types": [compute_type]} for entry in entries)
    return rows


def md_cell(text: str) -> str:
    return text.replace("|", "\\|")


def md_table(rows: list[dict], key: str, heading: str, compute_labels: dict[str, str]) -> str:
    lines = [f"| {heading} | Only for | Why |", "|---|---|---|"]
    for row in rows:
        only = ", ".join(compute_labels[c] for c in row["compute_types"]) or "all"
        lines.append(f"| `{row[key]}` | {only} | {md_cell(row['why'])} |")
    return "\n".join(lines)


def md_bullets(lines: list[str]) -> list[str]:
    return [f"- {line}" for line in lines]


def summary_rows(rows: list[dict], key: str) -> list[dict]:
    return [{key: r[key], "why": r["why"], "computeTypes": r["compute_types"]} for r in rows]


def ts_value(value) -> str:
    return json.dumps(value, indent=2)


def shell_by_name_block(lines: list[str]) -> list[str]:
    """Assignments the onboarding script reads by indirect name, which shellcheck cannot see."""
    return ["# shellcheck disable=SC2034  # read by name, per compute type", "{", *lines, "}"]


def discovery_rows(discovery: dict | None) -> list[dict]:
    """The read-only inventory calls a provider's policy.json declares under "discovery", one row per
    service: what is listed, through which API calls, relying on which grant, and which response fields
    Launchpad discards before anything is stored or shown."""
    if not discovery:
        return []
    return [
        {
            "service": read["service"],
            "label": read["label"],
            "api": read["api"],
            "calls": list(read["calls"]),
            "grant": read.get("role") or read.get("action") or read["grant"],
            "discards": list(read.get("discards", [])),
        }
        for read in discovery["reads"]
    ]


def md_discovery_section(rows: list[dict], grant_key: str, grant_heading: str) -> list[str]:
    if not rows:
        return []
    lines = [
        "**What the dashboard's inventory reads** (list and get calls only; nothing is created or changed)",
        "",
        f"| Inventory | API calls | {grant_heading} it relies on | Discarded from the response |",
        "|---|---|---|---|",
    ]
    for row in rows:
        calls = ", ".join(f"`{c}`" for c in row["calls"])
        discards = ", ".join(f"`{d}`" for d in row["discards"]) or "nothing sensitive is returned"
        lines.append(f"| {md_cell(row['label'])} | {calls} | `{row['grant']}` | {discards} |")
    lines.append("")
    return lines
