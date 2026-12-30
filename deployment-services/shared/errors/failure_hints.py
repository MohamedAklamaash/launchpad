"""Plain-language cause and fix for a failed provisioning, build, deploy, runtime check, source
connection or quota refusal.

The rules are data: `hints/<provider>.json` (cloud-specific errors) followed by
`hints/common.json` (Launchpad's own provider-neutral messages). Each rule is tried in
file order and the first whose pattern matches wins, so specific rules go before broad
ones. A rule may name the stages it applies to; without `stages` it applies to
`DEFAULT_STAGES`. Matching runs on the stored, already-redacted error text.

Every rule carries a `reason` (the cause), `next_step` (one-line summary) and `steps` (the
numbered fix: which screen, which setting, which command). A rule may add a `snippet`
({title, language, code}) the UI shows in a code block with a Copy button, and an `action`
({label, field}) that links to the application setting which fixes it.
"""
import json
import re
from functools import cache
from pathlib import Path

HINTS_DIR = Path(__file__).with_name("hints")
DEFAULT_STAGES = ("provision", "build", "deploy")
STAGES = DEFAULT_STAGES + ("runtime", "source", "quota")
_PROVIDER_ID = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_NOISE_LINE = re.compile(r"^\s*(\[Container\]\s+\S+\s+\S+\s+)?(Phase |Entering phase|Running command|Expanding |Assembling )")
UNMATCHED_CODE = "unmatched_failure"
FIRST_LINE_MAX = 300
GENERIC_STEPS = (
    "Open the full build log of this deploy in the deploy history below and read the lines around the first error.",
    "Retry the same commit with Retry. A failure caused by a busy network or a rate limit often passes the second time.",
    "If it fails the same way, open the application settings, check the port, Dockerfile path, build context and environment variables, then deploy again.",
)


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
                "stages": tuple(rule.get("stages", DEFAULT_STAGES)),
                "reason": rule["reason"],
                "next_step": rule["next_step"],
                "steps": list(rule["steps"]),
                "snippet": rule.get("snippet"),
                "action": rule.get("action"),
            })
    return tuple(rules)


def explain_failure(error_text: str | None, provider: str | None, stage: str | None = None) -> dict | None:
    """{code, reason, next_step, steps, snippet, action} for the first matching rule, or None. stage=None: any stage."""
    if not error_text:
        return None
    for rule in _rules(provider or ""):
        if (stage is None or stage in rule["stages"]) and rule["pattern"].search(error_text):
            return {key: rule[key] for key in ("code", "reason", "next_step", "steps", "snippet", "action")}
    return None


def first_error_line(error_text: str) -> str:
    lines = [line.strip() for line in error_text.splitlines() if line.strip()]
    real = [line for line in lines if not _NOISE_LINE.match(line)] or lines
    pick = next((line for line in real if re.search(r"error|fail|denied|exception|cannot|could not|not found", line, re.IGNORECASE)), real[0])
    return pick[:FIRST_LINE_MAX]


def explain_failure_or_generic(
    error_text: str | None, provider: str | None, stage: str | None = None, deployment_id: str | None = None,
) -> dict | None:
    """Like explain_failure, but an error nothing matches still gets the first real error line
    and three generic steps, never a bare raw error. None only when there is no error at all."""
    if not error_text:
        return None
    hint = explain_failure(error_text, provider, stage)
    if hint:
        return {**hint, "deployment_id": deployment_id}
    first_line = first_error_line(error_text)
    return {
        "code": UNMATCHED_CODE,
        "reason": f"Launchpad does not recognise this failure yet. The first error line is: {first_line}",
        "next_step": GENERIC_STEPS[0],
        "steps": list(GENERIC_STEPS),
        "snippet": None,
        "action": None,
        "deployment_id": deployment_id,
    }
