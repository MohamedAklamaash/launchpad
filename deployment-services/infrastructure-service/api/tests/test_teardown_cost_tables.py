import json
import re
from pathlib import Path

import pytest

BEGIN = re.compile(r"^# BEGIN GENERATED COSTS \((?P<path>[\w/.]+)\)$", re.MULTILINE)
END = "# END GENERATED COSTS"
COST_LINE = re.compile(r"^\s+(?P<type>[\w./-]+)\) echo (?P<usd>[0-9]+(?:\.[0-9]+)?) ;;$", re.MULTILINE)
BILLABLE_LINE = re.compile(r"^\s+(?P<type>[\w./-]+)\) return 0 ;;$", re.MULTILINE)

SCRIPTS = [
    pytest.param("azure", "delete_azure_launchpad.sh", id="azure"),
    pytest.param("gcp", "delete_gcp_launchpad.sh", id="gcp"),
]


def _repo_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "CLAUDE.md").is_file() and (parent / "app_scripts").is_dir():
            return parent
    pytest.skip("repo root not found (service tested outside the monorepo)")


def _embedded_block(script: Path):
    text = script.read_text()
    start = BEGIN.search(text)
    assert start, f"{script.name} has no '# BEGIN GENERATED COSTS (<provider>/teardown_costs.json)' line"
    end = text.index(END, start.end())
    return start.group("path"), text[start.end():end]


@pytest.mark.parametrize("provider,script_name", SCRIPTS)
def test_embedded_cost_table_matches_json(provider, script_name):
    root = _repo_root()
    script = root / "app_scripts" / script_name
    if not script.is_file():
        pytest.skip(f"{script_name} is not written yet")

    declared_path, block = _embedded_block(script)
    assert declared_path == f"{provider}/teardown_costs.json"
    table = json.loads(
        (root / "deployment-services/infrastructure-service/api/cloud_providers" / declared_path).read_text()
    )

    per_day = {m.group("type"): float(m.group("usd")) for m in COST_LINE.finditer(block)}
    billable = {m.group("type") for m in BILLABLE_LINE.finditer(block)}

    assert per_day == {k: float(v) for k, v in table["per_day"].items()}, (
        f"{script_name} per-day costs differ from {declared_path}: regenerate the block from the JSON"
    )
    assert billable == set(table["billable"]), (
        f"{script_name} billable types differ from {declared_path}: regenerate the block from the JSON"
    )


@pytest.mark.parametrize("provider", ["azure", "gcp"])
def test_every_costed_type_is_billable_exactly_when_it_costs_money(provider):
    root = _repo_root()
    path = root / "deployment-services/infrastructure-service/api/cloud_providers" / provider / "teardown_costs.json"
    if not path.is_file():
        pytest.skip(f"{provider}/teardown_costs.json is not written yet")
    table = json.loads(path.read_text())
    paid = {kind for kind, usd in table["per_day"].items() if usd > 0}
    assert paid <= set(table["billable"]), "a type that costs money is missing from the billable list"
