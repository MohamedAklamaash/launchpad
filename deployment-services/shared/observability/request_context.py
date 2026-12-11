import contextvars
import logging
import re
import uuid
from contextlib import contextmanager

REQUEST_ID_HEADER = "X-Request-ID"
JOB_FIELD = "request_id"
_VALID = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")

_request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)


def new_request_id() -> str:
    return uuid.uuid4().hex


def accept_request_id(candidate) -> str:
    if isinstance(candidate, bytes):
        candidate = candidate.decode("ascii", "replace")
    if isinstance(candidate, str) and _VALID.fullmatch(candidate):
        return candidate
    return new_request_id()


def get_request_id() -> str | None:
    return _request_id.get()


@contextmanager
def bound_request_id(candidate=None):
    token = _request_id.set(accept_request_id(candidate))
    try:
        yield _request_id.get()
    finally:
        _request_id.reset(token)


def stamp_job(job: dict) -> dict:
    current = get_request_id()
    if current and JOB_FIELD not in job:
        return {**job, JOB_FIELD: current}
    return job


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if not getattr(record, "request_id", None):
            record.request_id = get_request_id() or "-"
        return True


def run_in_job_context(job, fn, *args, **kwargs):
    candidate = job.get(JOB_FIELD) if isinstance(job, dict) else None
    with bound_request_id(candidate):
        return fn(*args, **kwargs)
