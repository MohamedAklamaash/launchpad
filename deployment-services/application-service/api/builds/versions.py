"""Which runtime version a repository asks for and whether the pinned builder has it. Ranges are
npm-style (engines.node) or plain versions (.python-version, runtime.txt); anything this does not
understand is treated as satisfiable, so an unusual range never blocks a build."""
import re

_PLAIN = re.compile(r"^\d+\.\d+\.\d+$")
_COMPARATOR = re.compile(r"^(>=|<=|>|<|=|\^|~)?v?(\d+|[xX*])(?:\.(\d+|[xX*]))?(?:\.(\d+|[xX*]))?$")
_WILDCARDS = ("x", "X", "*")


def parse_version(text: str) -> tuple[int, int, int] | None:
    if not _PLAIN.match(text.strip()):
        return None
    major, minor, patch = (int(part) for part in text.strip().split("."))
    return major, minor, patch


def _number(part: str | None) -> int | None:
    return None if part is None or part in _WILDCARDS else int(part)


def _range_for(op: str, major: int, minor: int | None, patch: int | None) -> tuple[tuple, tuple]:
    low = (major, minor or 0, patch or 0)
    if op == "^" and minor is not None and major == 0:
        return low, (0, minor + 1, 0)
    if op == "~" and minor is not None:
        return low, (major, minor + 1, 0)
    if op in ("", "=") and minor is not None:
        return low, (major, minor, patch + 1) if patch is not None else (major, minor + 1, 0)
    return low, (major + 1, 0, 0)


def _meets(version: tuple, token: str) -> bool | None:
    match = _COMPARATOR.match(token)
    if not match:
        return None
    op = match.group(1) or ""
    major, minor, patch = (_number(match.group(i)) for i in (2, 3, 4))
    if major is None:
        return True
    if op in ("", "=", "^", "~"):
        low, high = _range_for(op, major, minor, patch)
        return low <= version < high
    bound = (major, minor or 0, patch or 0)
    return {">=": version >= bound, ">": version > bound, "<=": version <= bound, "<": version < bound}[op]


def _clause_tokens(clause: str) -> list[str]:
    return re.sub(r"(>=|<=|>|<|=|\^|~)\s+", r"\1", clause.strip()).split()


def satisfiable(requested: str, available: tuple[str, ...]) -> bool:
    """True when some available version meets `requested`, or when `requested` cannot be read."""
    versions = [v for v in (parse_version(a) for a in available) if v]
    clauses = [_clause_tokens(c) for c in requested.split("||") if c.strip()]
    if not clauses or not versions:
        return True
    for tokens in clauses:
        results = [[_meets(version, token) for token in tokens] for version in versions]
        if any(r is None for row in results for r in row):
            return True
        if any(all(row) for row in results):
            return True
    return False


def available_lines(available: tuple[str, ...]) -> str:
    seen: list[str] = []
    for item in available:
        line = ".".join(item.split(".")[:2]) if item.startswith("3.") else item.split(".")[0]
        if line not in seen:
            seen.append(line)
    return ", ".join(seen)
