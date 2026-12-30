"""The read-only preview of a proposal: per file, the lines Launchpad would commit, numbered the way
a pull request shows them."""
import difflib
import re

from api.fixes.model import FixFile, FixProposal

_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
CONTEXT_LINES = 3


def _numbered(old: list[str], new: list[str]) -> list[dict]:
    rows: list[dict] = []
    old_no = new_no = 0
    for raw in difflib.unified_diff(old, new, lineterm="", n=CONTEXT_LINES):
        if raw.startswith(("---", "+++")):
            continue
        if match := _HUNK.match(raw):
            old_no, new_no = int(match.group(1)), int(match.group(2))
            rows.append({"type": "hunk", "text": raw, "old_no": None, "new_no": None})
        elif raw.startswith("+"):
            rows.append({"type": "add", "text": raw[1:], "old_no": None, "new_no": new_no})
            new_no += 1
        elif raw.startswith("-"):
            rows.append({"type": "del", "text": raw[1:], "old_no": old_no, "new_no": None})
            old_no += 1
        else:
            rows.append({"type": "ctx", "text": raw[1:], "old_no": old_no, "new_no": new_no})
            old_no += 1
            new_no += 1
    return rows


def file_diff(file: FixFile) -> dict:
    status = "added" if file.is_new else "mode" if file.content is None else "modified"
    lines = []
    if status != "mode":
        lines = _numbered((file.original or "").splitlines(), (file.content or "").splitlines())
    return {"path": file.path, "status": status, "mode": file.mode, "previous_mode": file.previous_mode, "lines": lines}


def proposal_dict(proposal: FixProposal) -> dict:
    return {
        "id": proposal.id, "title": proposal.title, "explanation": proposal.explanation,
        "addresses": list(proposal.addresses), "resolves_refusal": proposal.resolves_refusal,
        "files": [file_diff(f) for f in proposal.files],
    }
