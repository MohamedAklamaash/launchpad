import json
import re

_INDENT = re.compile(r"^([ \t]+)\S", re.MULTILINE)


def _indent(text: str) -> str | int | None:
    match = _INDENT.search(text)
    if match is None:
        return None
    lead = match.group(1)
    return "\t" if lead.startswith("\t") else len(lead)


def _dump(data: dict, indent, trailing_newline: bool) -> str:
    return json.dumps(data, indent=indent, ensure_ascii=False) + ("\n" if trailing_newline else "")


def parse_stable(text: str) -> tuple[dict, str | int] | None:
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict) or "\r" in text:
        return None
    indent = _indent(text)
    if indent is None or _dump(data, indent, text.endswith("\n")) != text:
        return None
    return data, indent


def set_in_section(text: str, section: str, values: dict[str, str]) -> str | None:
    parsed = parse_stable(text)
    if parsed is None:
        return None
    data, indent = parsed
    current = data.setdefault(section, {})
    if not isinstance(current, dict):
        return None
    current.update(values)
    return _dump(data, indent, text.endswith("\n"))
