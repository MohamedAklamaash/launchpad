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
