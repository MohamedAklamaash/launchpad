import re
from collections.abc import Iterable
from dataclasses import dataclass

from api.services.provisioning_messages import (
    MARKER_PATTERNS as LAYOUT_MESSAGE_PATTERNS,
)
from api.validators import EKS_PUBLIC_ACCESS_CIDRS_GUIDANCE
from shared.mode import DEMO_INFRASTRUCTURE_MESSAGE, PLATFORM_AWS_NOT_CONFIGURED_MESSAGE

REDACTED = "<redacted>"
WITHHELD_DIAGNOSTIC = "Error: <diagnostic withheld: contained a credential>"
MAX_DIAGNOSTIC_CHARS = 16_000

_WITHHELD_MARKER = re.compile(r"^… \((\d+) lines withheld\)$")
_STRUCTURAL = re.compile(r"^[╷│╵\s]*$")

_MARKER = re.compile(
    r"^(?:"
    r"\[INIT\]|\[COMMAND\]|\[ERROR\]|\[FAILED UPDATE\]|\[FAILED CHECK\]|\[DESTROY\]"
    r"|\[OUTPUT\] parsed keys: .*|\[OUTPUT FETCH FAILED\]|\[MOCK.*"
    r"|(?:\[[0-9T:+.Z-]+\] )?\[phase:[a-z0-9-]+\]"
    r"|\[k8s\]|\[alb-wait\]|\[bootstrap-error\]|\[BOOTSTRAP\]"
    r"|EKS_BOOTSTRAP_ALB_TIMED_OUT"
    r"|Retry \d+:|Update failed(?:; environment restored to ACTIVE)?:"
    r"|Cleanup:(?: All resources were destroyed\.)?"
    r"|WARNING: Cleanup failed\. Manual cleanup required in AWS account\."
    r"|Destroy failed:|Destroy blocked: \d+ database\(s\) must be deleted first"
    r"|Apply succeeded but reading outputs failed:|Terraform execution failed:"
    r"|could not read terraform outputs; reprovision to retry"
    r"|Provisioning failed after \d+ attempts due to a temporary AWS or Terraform error\."
    r" Reprovision to try again\."
    r"|Missing AWS credentials for terraform execution"
    r"|(?:PROVISIONING|UPDATING|DESTROYING) (?:update could not be recovered after \d+ attempts;"
    r" environment returned to ACTIVE|abandoned after \d+ recovery attempts)"
    r"|Refusing (?:to provision a mock infrastructure outside dev mode"
    r"|mock provisioning against a real infrastructure"
    r"|real AssumeRole against a mock infrastructure|mock AssumeRole against a real infrastructure)"
    r"|Invalid (?:aws_region|vpc_cidr|database name|cloud provider)"
    r"|AWS Account ID is required in the infrastructure code field"
    r"|" + re.escape(WITHHELD_DIAGNOSTIC) + r"(?: \(\w+\))?"
    r"|" + re.escape(EKS_PUBLIC_ACCESS_CIDRS_GUIDANCE) +
    r"|" + re.escape(DEMO_INFRASTRUCTURE_MESSAGE) +
    r"|" + re.escape(PLATFORM_AWS_NOT_CONFIGURED_MESSAGE) +
    "".join("|" + pattern for pattern in LAYOUT_MESSAGE_PATTERNS) +
    r")"
)

_LIFECYCLE = re.compile(
    r'^(?P<addr>[\w"\[\]-]+(?:\.[\w"\[\]-]+)+): '
    r"(?P<verb>Creating|Creation complete|Modifying|Modifications complete|Destroying"
    r"|Destruction complete|Still creating|Still destroying|Still modifying|Refreshing state"
    r"|Reading|Read complete)"
    r"(?P<after>\.\.\.| after \d+[\dhms]*)"
    r"(?P<elapsed> \[\d+[\dhms]* elapsed\])?"
    r"(?P<id> \[id=[^\]]*\])?\s*$"
)
_SUMMARY = re.compile(r"^(?:Plan: |Apply complete! |Destroy complete! |No changes\. |Outputs:$)")
_BLOCK_START = re.compile(r"^[╷│ ]*(?:Error|Warning): ")
_CLIENT_ERROR = re.compile(r"An error occurred \((\w+)\) when calling the (\w+) operation")
_CLIENT_ERROR_TO_EOL = re.compile(_CLIENT_ERROR.pattern + r".*$")
_CLIENT_ERROR_REDUCED = r"An error occurred (\1) when calling the \2 operation"

_BLOCK_SCRUBS = (
    re.compile(r"(?:AKIA|ASIA)[A-Z0-9]{16}"),
    re.compile(r"(?<![A-Za-z0-9_])[A-Za-z0-9]{32}(?![A-Za-z0-9_])"),
    re.compile(r"arn:aws:iam::\d{12}:user/\S+"),
    re.compile(r"/dev/shm/tf-\S+"),
)
_WRAPPED_CHECKS = (*_BLOCK_SCRUBS, _CLIENT_ERROR)
_WITHHELD_RESOURCE_WORDS = re.compile(r"elasticache|secretsmanager|random_password", re.IGNORECASE)
_ERROR_CODE = re.compile(
    r"An error occurred \((\w+)\)"
    r"|api error (\w+):"
    r"|\b([A-Z][A-Za-z]+?(?:Exception|Fault|Error|Denied|Value|Combination|Found|Exists"
    r"|Exceeded|Unavailable|Operation|InUse|State|Capacity|Violation|Throttling|Conflict))(?=:)"
)
_SEAM = re.compile(r"\n[ \t]*[╷│╵]?[ \t]*")
_PARAGRAPH_BREAK = re.compile(r"\n[ \t]*[╷│╵]?[ \t]*(?=\n|$)")


@dataclass(frozen=True)
class RedactionResult:
    text: str
    kept_lines: int
    withheld_lines: int


def scrub_exact_values(text: str, values: Iterable[str]) -> str:
    for value in values:
        if value:
            text = text.replace(value, REDACTED)
    return text


def redact_provisioning_text(text: str | None, *, secrets: Iterable[str] = ()) -> RedactionResult:
    secrets = tuple(s for s in secrets if s)
    if not text:
        return RedactionResult("", 0, 0)
    return _Redactor(secrets).run(scrub_exact_values(text, secrets))


def clip_tail(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    lines = text[-limit:].split("\n")
    first_complete = 0 if text[-limit - 1] == "\n" else 1
    start = next((k for k in range(first_complete, len(lines)) if not _continues_block(lines[k])), len(lines))
    return "\n".join(lines[start:])


def clip_head(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    end = text.rfind("\n", 0, limit + 1)
    return text[:end] if end != -1 else text[:limit]


def _dewrap(text: str) -> str:
    return "\n".join(_SEAM.sub("", paragraph) for paragraph in _PARAGRAPH_BREAK.split(text))


class _Redactor:
    def __init__(self, secrets: tuple[str, ...]):
        self._secrets = secrets
        self._out: list[str] = []
        self._kept = 0
        self._withheld = 0
        self._pending = 0

    def run(self, text: str) -> RedactionResult:
        lines = text.split("\n")
        i = 0
        while i < len(lines):
            i = self._step(lines, i)
        self._flush()
        return RedactionResult("\n".join(self._out), self._kept, self._withheld)

    def _step(self, lines: list[str], i: int) -> int:
        line = lines[i]
        if _STRUCTURAL.match(line):
            return i + 1
        if withheld := _WITHHELD_MARKER.match(line):
            self._pending += int(withheld.group(1))
            return i + 1
        if marker := _MARKER.match(line):
            self._keep(marker.group(0).rstrip())
            tail = line[marker.end():].strip()
            if not tail:
                return i + 1
            lines[i] = tail
            return i
        if lifecycle := _LIFECYCLE.match(line):
            self._keep(_rebuild_lifecycle(lifecycle))
            return i + 1
        if _SUMMARY.match(line):
            self._keep(line)
            return i + 1
        if _BLOCK_START.match(line):
            end = _block_end(lines, i)
            for rendered in self._render_block(lines[i:end]):
                self._keep(rendered)
            return end
        if client_error := _CLIENT_ERROR.search(line):
            self._keep(client_error.expand(_CLIENT_ERROR_REDUCED))
            return i + 1
        self._pending += 1
        return i + 1

    def _keep(self, line: str) -> None:
        self._flush()
        self._out.append(line)
        self._kept += 1

    def _flush(self) -> None:
        if self._pending:
            self._out.append(f"… ({self._pending} lines withheld)")
            self._withheld += self._pending
            self._pending = 0

    def _render_block(self, block: list[str]) -> list[str]:
        text = "\n".join(block)
        if len(text) > MAX_DIAGNOSTIC_CHARS or self._withhold_whole(block):
            return [_withheld_marker(text)]
        return [_scrub_block_line(line) for line in block]

    def _withhold_whole(self, block: list[str]) -> bool:
        dewrapped = _dewrap("\n".join(block))
        if _WITHHELD_RESOURCE_WORDS.search(dewrapped):
            return True
        if any(secret in dewrapped for secret in self._secrets):
            return True
        neutralised = _dewrap("\n".join(_neutralise_line(line) for line in block))
        return any(pattern.search(neutralised) for pattern in _WRAPPED_CHECKS)


def _rebuild_lifecycle(match: re.Match) -> str:
    masked_id = " [id=…]" if match.group("id") else ""
    return (f"{match.group('addr')}: {match.group('verb')}{match.group('after')}"
            f"{match.group('elapsed') or ''}{masked_id}")


def _block_end(lines: list[str], start: int) -> int:
    end = start + 1
    while end < len(lines) and "╵" not in lines[end - 1] and _continues_block(lines[end]):
        end += 1
    return end


_BLOCK_TERMINATORS = (_WITHHELD_MARKER, _MARKER, _LIFECYCLE, _SUMMARY, _BLOCK_START, _CLIENT_ERROR)


def _continues_block(line: str) -> bool:
    return bool(line.strip()) and not any(pattern.match(line) for pattern in _BLOCK_TERMINATORS)


def _withheld_marker(text: str) -> str:
    match = _ERROR_CODE.search(text)
    if not match:
        return WITHHELD_DIAGNOSTIC
    code = next(group for group in match.groups() if group)
    if any(pattern.search(code) for pattern in _BLOCK_SCRUBS):
        return WITHHELD_DIAGNOSTIC
    return f"{WITHHELD_DIAGNOSTIC} ({code})"


def _scrub_block_line(line: str) -> str:
    line = _CLIENT_ERROR_TO_EOL.sub(_CLIENT_ERROR_REDUCED, line)
    for pattern in _BLOCK_SCRUBS:
        line = pattern.sub(REDACTED, line)
    return line


def _neutralise_line(line: str) -> str:
    return _CLIENT_ERROR_TO_EOL.sub("", _scrub_block_line(line))
