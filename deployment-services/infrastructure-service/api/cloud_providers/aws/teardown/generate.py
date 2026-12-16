"""Render the AWS teardown resource catalog into the customer-run verifier.

    python .../aws/teardown/generate.py --check    # CI gate: fail if the script drifted
    python .../aws/teardown/generate.py --write    # regenerate after editing resources.json

`app_scripts/verify_cleanup.sh` runs in a customer's CloudShell from a pinned URL, so it
cannot read resources.json at run time: the catalog is baked into a generated region.
Stdlib only, no Django.
"""

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CATALOG_PATH = HERE / "resources.json"
REPO_ROOT = HERE.parents[5]
SCRIPT_PATH = REPO_ROOT / "app_scripts" / "verify_cleanup.sh"

BEGIN = "# BEGIN GENERATED resource catalog"
END = "# END GENERATED resource catalog"
SOURCE_HINT = "deployment-services/infrastructure-service/api/cloud_providers/aws/teardown/resources.json"


def load_catalog() -> dict:
    return json.loads(CATALOG_PATH.read_text())


def _field(value) -> str:
    text = "" if value is None else str(value)
    if any(c in text for c in ("|", "\t", "\n", "'", "%", "\\")):
        raise ValueError(f"catalog value may not contain a pipe, tab, newline, quote, percent or backslash: {text!r}")
    return text


def _usd(value) -> str:
    return "" if value is None else f"{float(value):.3f}"


def _row(entry: dict) -> str:
    fields = [
        entry["kind"], "1" if entry["billable"] else "0", _usd(entry["usd_per_day"]),
        entry["label"], entry["manual"],
    ]
    return "|".join(_field(f) for f in fields)


def render_region(catalog: dict) -> str:
    lines = [
        BEGIN,
        f"# Source: {SOURCE_HINT} (prices as of {catalog['prices_as_of']}). Do not edit by hand.",
        "# Prints: kind|billable(1/0)|usd_per_day|label|manual command template",
        "_resource_info() {",
        '  case "$1" in',
    ]
    for entry in catalog["resources"]:
        lines.append(f"    {entry['arn_pattern']}) printf '{_row(entry)}\\n' ;;")
    lines.append(f"    *) printf '{_row(catalog['unknown'])}\\n' ;;")
    lines += ["  esac", "}", END]
    return "\n".join(lines)


def render_script(current: str, catalog: dict) -> str:
    start, end = current.find(BEGIN), current.find(END)
    if start < 0 or end < 0 or end < start:
        raise ValueError(f"{SCRIPT_PATH.name} has no '{BEGIN}' ... '{END}' region")
    return current[:start] + render_region(catalog) + current[end + len(END):]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)

    current = SCRIPT_PATH.read_text()
    wanted = render_script(current, load_catalog())
    if args.write:
        if wanted != current:
            SCRIPT_PATH.write_text(wanted)
            print(f"wrote {SCRIPT_PATH.relative_to(REPO_ROOT)}")
        return 0
    if wanted != current:
        print(f"{SCRIPT_PATH.relative_to(REPO_ROOT)} drifted from {SOURCE_HINT}; run generate.py --write",
              file=sys.stderr)
        return 1
    print("AWS teardown catalog: verify_cleanup.sh is up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
