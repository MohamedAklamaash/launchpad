"""Variable names a repository says it needs, read from a root `.env.example` (or a sibling spelling).
Names only: a value in an example file is a placeholder and never leaves this module."""
import re
from collections.abc import Callable

EXAMPLE_FILES = (".env.example", ".env.sample", ".env.template", "env.example", ".env.dist")
MAX_KEYS = 40
_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")


def parse_keys(text: str) -> list[str]:
    keys: list[str] = []
    for line in text.splitlines():
        match = _LINE.match(line)
        if match and match.group(1) not in keys:
            keys.append(match.group(1))
        if len(keys) >= MAX_KEYS:
            break
    return keys


def env_example_keys(paths: list[str], read_file: Callable[[str], str | None]) -> list[str]:
    present = set(paths)
    for name in EXAMPLE_FILES:
        if name in present:
            return parse_keys(read_file(name) or "")
    return []


MOCK_ENV_KEYS = {"storefront": ["DATABASE_URL", "SESSION_SECRET"], "orders-api": ["DATABASE_URL"]}
