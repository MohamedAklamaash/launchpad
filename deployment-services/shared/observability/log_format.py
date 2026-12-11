import json
import logging
import os
import re
import traceback
from datetime import UTC, datetime

from shared.observability.request_context import RequestIdFilter

REDACTED = "[REDACTED]"

SENSITIVE_KEY = re.compile(
    r"pass(word|wd)?|secret|token|authorization|api[_-]?key|private[_-]?key|credential"
    r"|cookie|session[_-]?id|signature|access[_-]?key|otp|envs?$|certificate|assertion|pkcs12|pfx",
    re.IGNORECASE,
)

_VALUE_PATTERNS = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL), REDACTED),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 " + REDACTED),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]+"), REDACTED),
    (re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"), REDACTED),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b"), REDACTED),
    (re.compile(r"\b(sk|rk|pk)_(live|test)_[A-Za-z0-9]{10,}\b"), REDACTED),
    (re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b"), REDACTED),
    (re.compile(r"([a-z][a-z0-9+.-]*://[^:/\s@]*):[^@\s/]+@", re.IGNORECASE), r"\1:" + REDACTED + "@"),
    (
        re.compile(
            r"(?i)\b([\w.-]*(?:password|passwd|secret|token|api[_-]?key|access[_-]?key|signature)[\w.-]*)"
            r"(\s*[=:]\s*|\"\s*:\s*\"|'\s*:\s*')([^\s&,;\"'}]+)"
        ),
        r"\1\2" + REDACTED,
    ),
)

_RESERVED = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime", "request_id"}


def redact_text(text: str) -> str:
    for pattern, replacement in _VALUE_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact_value(value, key: str | None = None, depth: int = 0):
    if key is not None and SENSITIVE_KEY.search(key):
        return REDACTED
    if depth > 6:
        return "[TRUNCATED]"
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {str(k): redact_value(v, str(k), depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [redact_value(v, None, depth + 1) for v in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redact_text(str(value))


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str = ""):
        super().__init__()
        self.service = service or os.environ.get("SERVICE_NAME", "")

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": redact_text(record.getMessage()),
            "request_id": getattr(record, "request_id", None) or "-",
        }
        if self.service:
            entry["service"] = self.service
        for key, value in record.__dict__.items():
            if key not in _RESERVED and not key.startswith("_"):
                entry[key] = redact_value(value, key)
        if record.exc_info:
            entry["exc"] = redact_text("".join(traceback.format_exception(*record.exc_info)))
        return json.dumps(entry, default=str, ensure_ascii=False)


def build_logging(service: str, log_dir: str | None = None, quiet: tuple[str, ...] = ()) -> dict:
    handlers = {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "json",
            "filters": ["request_id"],
        },
    }
    if log_dir:
        handlers["file"] = {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": os.path.join(log_dir, "app.log"),
            "maxBytes": 10485760,
            "backupCount": 5,
            "formatter": "json",
            "filters": ["request_id"],
        }
    names = list(handlers)
    level = os.environ.get("LOG_LEVEL", "INFO").upper()
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "filters": {"request_id": {"()": RequestIdFilter}},
        "formatters": {"json": {"()": JsonFormatter, "service": service}},
        "handlers": handlers,
        "root": {"handlers": names, "level": level},
        "loggers": {
            "django": {"handlers": names, "level": level, "propagate": False},
            **{name: {"handlers": names, "level": "WARNING", "propagate": False} for name in quiet},
        },
    }
