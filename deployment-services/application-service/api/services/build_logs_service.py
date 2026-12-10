import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from aws import platform_builder
from botocore.config import Config
from botocore.exceptions import ClientError, ConnectTimeoutError, ReadTimeoutError

from api.services.build_logs_cursor import decode_cursor, encode_cursor
from api.services.owner_only import get_owner_authorized_app

CONTAINERS = (platform_builder.INIT_CONTAINER_NAME, platform_builder.KANIKO_CONTAINER_NAME)
IN_PROGRESS_STATUSES = ("BUILDING", "PUSHING_IMAGE")

DEFAULT_EVENTS_PER_STREAM = 200
MAX_EVENTS_PER_STREAM = 500
MAX_MESSAGE_BYTES = 4096
MAX_TOTAL_BYTES = 256 * 1024
TRUNCATION_MARKER = "...[truncated]"
CALL_DEADLINE_SECONDS = 6.0

BUDGET_CONNECT_TIMEOUT = 2
BUDGET_MAX_READ_TIMEOUT = 4.0
BUDGET_MIN_READ_TIMEOUT = 1.0


def _budget_config(deadline: float) -> Config:
    remaining = deadline - time.monotonic()
    read_timeout = max(BUDGET_MIN_READ_TIMEOUT, min(BUDGET_MAX_READ_TIMEOUT, remaining))
    max_attempts = 1 if remaining < BUDGET_MAX_READ_TIMEOUT else 2
    return Config(
        connect_timeout=BUDGET_CONNECT_TIMEOUT, read_timeout=read_timeout,
        retries={"max_attempts": max_attempts, "mode": "standard"},
    )


class NoBuildError(LookupError):
    pass


class LegacyBuildError(Exception):
    code = "legacy_build"


class UpstreamError(Exception):
    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.code = code


@dataclass
class BuildLogsResult:
    events: list
    next_cursor: str | None
    complete: bool
    build_id: str
    infra_id: object
    event_count: int
    total_bytes: int


@dataclass
class BuildStreamContext:
    app: object
    build_id: str
    task_id: str
    mock: bool
    finished: bool
    logs_client: object = None
    log_group: str | None = None


def _mock_build_lines(app, build_id) -> list[str]:
    """What a finished demo-mode build shows: the shape of a real build, built only from the
    app's own settings, and labelled as a simulation. Nothing here is provider-specific."""
    commit = (getattr(app, "project_commit_hash", None) or "")[:7] or "HEAD"
    branch = getattr(app, "project_branch", None) or "main"
    dockerfile = getattr(app, "dockerfile_path", None) or "Dockerfile"
    context = getattr(app, "build_context", None) or "."
    tag = f"{app.name}:{str(build_id)[:12]}"
    return [
        "Mock build (dev mode): nothing was built or pushed. A real build streams the builder's output here.",
        f"Fetching {getattr(app, 'project_remote_url', '') or 'the repository'} at {branch} ({commit})",
        f"Building {dockerfile} (context {context}) on Launchpad's builders",
        "Resolving base image layers",
        "Running the Dockerfile's build steps",
        f"Pushing image {tag} to the registry in your account",
        "Build finished",
        *_simulated_deploy_lines(app, build_id),
    ]


def _simulated_deploy_lines(app, build_id) -> list[str]:
    from api.runtimes.registry import simulated_deploy_lines

    return simulated_deploy_lines(app, build_id)


class BuildLogsService:
    def get_logs(self, *, user_id, app_id, deployment_id, cursor, limit, actor=None) -> BuildLogsResult:
        app = get_owner_authorized_app(user_id, app_id, actor)
        build_id, task_id, finished = self._resolve_build(app, deployment_id)

        tokens: dict = {}
        if cursor:
            payload = decode_cursor(cursor, app_id=app.id, user_id=user_id, build_id=build_id)
            tokens = payload["t"]

        if task_id.startswith(platform_builder.MOCK_TASK_ID_PREFIX):
            return self._mock_result(app, build_id)

        per_stream_limit = _clamp_limit(limit)
        deadline = time.monotonic() + CALL_DEADLINE_SECONDS
        session = platform_builder.launcher_session_for_read(config=_budget_config(deadline))
        logs_client = session.client("logs", config=_budget_config(deadline))
        log_group = platform_builder.build_log_group()

        raw_events = []
        next_tokens = {}
        caught_up = True
        for container in CONTAINERS:
            stream_name = f"{platform_builder.LOG_STREAM_PREFIX}/{container}/{task_id}"
            events, forward_token, stream_caught_up = self._fetch_stream(
                logs_client, log_group, stream_name, tokens.get(container), per_stream_limit,
            )
            next_tokens[container] = forward_token
            caught_up = caught_up and stream_caught_up
            for event in events:
                raw_events.append((event.get("timestamp", 0), container, event.get("message", "")))

        raw_events.sort(key=lambda e: e[0])
        events_out, total_bytes = _cap_and_sanitize(raw_events)
        complete = finished and caught_up

        next_cursor = None
        if not complete:
            next_cursor = encode_cursor(app_id=app.id, user_id=user_id, build_id=build_id, tokens=next_tokens)

        return BuildLogsResult(
            events=events_out, next_cursor=next_cursor, complete=complete, build_id=build_id,
            infra_id=app.infrastructure_id, event_count=len(events_out), total_bytes=total_bytes,
        )

    def _resolve_build(self, app, deployment_id):
        if deployment_id is not None:
            from api.models.deployment import Deployment

            try:
                deployment = Deployment.objects.get(id=deployment_id, application=app)
            except Deployment.DoesNotExist:
                raise NoBuildError("Deployment not found") from None
            if not deployment.build_id:
                raise NoBuildError("This deployment has no associated build")
            if not deployment.build_task_id:
                raise LegacyBuildError("This deployment used the legacy CodeBuild path")
            return deployment.build_id, deployment.build_task_id, True

        if not app.build_id:
            raise NoBuildError("No build associated with this application")
        if not app.build_task_id:
            raise LegacyBuildError("The current build used the legacy CodeBuild path")
        if app.status not in IN_PROGRESS_STATUSES:
            raise NoBuildError("No in-progress build")
        return app.build_id, app.build_task_id, False

    def _fetch_stream(self, logs_client, log_group, stream_name, token, limit):
        kwargs = {
            "logGroupName": log_group, "logStreamName": stream_name,
            "startFromHead": True, "limit": limit,
        }
        if token:
            kwargs["nextToken"] = token
        try:
            response = logs_client.get_log_events(**kwargs)
        except logs_client.exceptions.ResourceNotFoundException:
            return [], token, True
        except (ConnectTimeoutError, ReadTimeoutError) as e:
            raise UpstreamError("Timed out contacting the build log stream", code="Timeout") from e
        except ClientError as e:
            raise UpstreamError("Upstream call failed", code=_aws_error_code(e)) from e

        events = response.get("events", [])
        forward_token = response.get("nextForwardToken") or token
        stream_caught_up = len(events) < limit
        return events, forward_token, stream_caught_up

    def _mock_result(self, app, build_id) -> BuildLogsResult:
        timestamp = datetime.now(timezone.utc).isoformat()
        events = [
            {"timestamp": timestamp, "container": platform_builder.KANIKO_CONTAINER_NAME, "message": line}
            for line in _mock_build_lines(app, build_id)
        ]
        return BuildLogsResult(
            events=events, next_cursor=None, complete=True, build_id=build_id,
            infra_id=app.infrastructure_id, event_count=len(events),
            total_bytes=sum(len(e["message"].encode("utf-8")) for e in events),
        )

    def mock_stream_event(self) -> dict:
        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "container": platform_builder.KANIKO_CONTAINER_NAME,
            "message": "Mock build (dev mode): no platform build logs are produced.",
        }

    def open_stream(self, *, user_id, app_id, deployment_id, actor=None) -> BuildStreamContext:
        app = get_owner_authorized_app(user_id, app_id, actor)
        build_id, task_id, finished = self._resolve_build(app, deployment_id)
        mock = task_id.startswith(platform_builder.MOCK_TASK_ID_PREFIX)

        logs_client = None
        log_group = None
        if not mock:
            deadline = time.monotonic() + CALL_DEADLINE_SECONDS
            session = platform_builder.launcher_session_for_read(config=_budget_config(deadline))
            logs_client = session.client("logs", config=_budget_config(deadline))
            log_group = platform_builder.build_log_group()

        return BuildStreamContext(
            app=app, build_id=build_id, task_id=task_id, mock=mock, finished=finished,
            logs_client=logs_client, log_group=log_group,
        )

    def tail_stream(self, ctx: BuildStreamContext, tokens: dict, limit=None):
        per_stream_limit = _clamp_limit(limit)
        raw_events = []
        next_tokens = {}
        caught_up = True
        for container in CONTAINERS:
            stream_name = f"{platform_builder.LOG_STREAM_PREFIX}/{container}/{ctx.task_id}"
            events, forward_token, stream_caught_up = self._fetch_stream(
                ctx.logs_client, ctx.log_group, stream_name, tokens.get(container), per_stream_limit,
            )
            next_tokens[container] = forward_token
            caught_up = caught_up and stream_caught_up
            for event in events:
                raw_events.append((event.get("timestamp", 0), container, event.get("message", "")))

        raw_events.sort(key=lambda e: e[0])
        events_out, _ = _cap_and_sanitize(raw_events)
        return events_out, next_tokens, caught_up


_ERROR_CODE_RE = re.compile(r"[A-Za-z0-9.]{1,64}")


def _aws_error_code(exc: ClientError) -> str:
    code = exc.response.get("Error", {}).get("Code", "Unknown")
    return code if _ERROR_CODE_RE.fullmatch(code) else "Unknown"


def _clamp_limit(limit) -> int:
    if limit is None:
        return DEFAULT_EVENTS_PER_STREAM
    return max(1, min(MAX_EVENTS_PER_STREAM, int(limit)))


_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_UNSAFE_CODEPOINTS = (
    list(range(0x09)) + list(range(0x0B, 0x20)) + [0x7F]
    + list(range(0x80, 0xA0))
    + list(range(0x202A, 0x202F))
    + list(range(0x2066, 0x206A))
)
_UNSAFE_CHAR_RE = re.compile("[" + "".join(chr(c) for c in _UNSAFE_CODEPOINTS) + "]")

_CREDENTIAL_PATTERNS = (
    re.compile(r"(?:AKIA|ASIA)[A-Z0-9]{16}"),
    re.compile(r"(?i)\bAuthorization:\s*(?:Basic|Bearer)\s+\S+"),
    re.compile(r'"auth"\s*:\s*"[A-Za-z0-9+/=]+"'),
    re.compile(r"(?i)\baws_secret_access_key\s*[=:]\s*\S+"),
    re.compile(r"(?i)\baws_session_token\s*[=:]\s*\S+"),
    re.compile(r'"(?:password|identitytoken|registrytoken)"\s*:\s*"[^"]+"'),
    re.compile(r"\bgh[ps]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"(?i)x-access-token:[^@\s]+@"),
)


def _sanitize_message(message: str) -> str:
    message = _ANSI_ESCAPE_RE.sub("", message)
    message = _UNSAFE_CHAR_RE.sub("�", message)
    for pattern in _CREDENTIAL_PATTERNS:
        message = pattern.sub("<redacted>", message)
    return message


def _truncate_message(message: str) -> str:
    message = _sanitize_message(message)
    raw = message.encode("utf-8", "replace")
    if len(raw) <= MAX_MESSAGE_BYTES:
        return message
    return raw[:MAX_MESSAGE_BYTES].decode("utf-8", "ignore") + TRUNCATION_MARKER


def _cap_and_sanitize(raw_events) -> tuple:
    events = []
    total_bytes = 0
    for timestamp_ms, container, message in raw_events:
        if total_bytes >= MAX_TOTAL_BYTES:
            break
        message = _truncate_message(message)
        total_bytes += len(message.encode("utf-8", "replace"))
        events.append({
            "timestamp": datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc).isoformat(),
            "message": message,
            "container": container,
        })
    return events, total_bytes
