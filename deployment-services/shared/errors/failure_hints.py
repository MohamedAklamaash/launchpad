"""Plain-language reason and next step for a failed provisioning, build or deploy.

The rules are data: `hints/<provider>.json` (cloud-specific errors) followed by
`hints/common.json` (Launchpad's own provider-neutral messages). Each rule is tried in
file order and the first whose pattern matches wins, so specific rules go before broad
ones. A rule may name the stages it applies to (`provision`, `build`, `deploy`); without
`stages` it applies to all. Matching runs on the stored, already-redacted error text.
"""
import json
import re
from functools import cache
from pathlib import Path

HINTS_DIR = Path(__file__).with_name("hints")
STAGES = ("provision", "build", "deploy")
_PROVIDER_ID = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


@cache
def _rules(provider: str) -> tuple:
    names = [f"{provider}.json"] if _PROVIDER_ID.match(provider or "") else []
    rules = []
    for name in [*names, "common.json"]:
        path = HINTS_DIR / name
        if not path.is_file():
            continue
        for rule in json.loads(path.read_text())["rules"]:
            rules.append({
                "code": rule["code"],
                "pattern": re.compile(rule["match"], re.IGNORECASE),
                "stages": tuple(rule.get("stages", STAGES)),
                "reason": rule["reason"],
                "next_step": rule["next_step"],
            })
    return tuple(rules)


def explain_failure(error_text: str | None, provider: str | None, stage: str | None = None) -> dict | None:
    """{code, reason, next_step} for the first matching rule, or None. stage=None: any stage."""
    if not error_text:
        return None
    for rule in _rules(provider or ""):
        if (stage is None or stage in rule["stages"]) and rule["pattern"].search(error_text):
            return {"code": rule["code"], "reason": rule["reason"], "next_step": rule["next_step"]}
    return None
