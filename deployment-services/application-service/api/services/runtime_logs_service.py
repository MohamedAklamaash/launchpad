import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from aws.session import create_boto3_session, gate_mismatch
from botocore.config import Config
from botocore.exceptions import ClientError, ConnectTimeoutError, ReadTimeoutError
from kubernetes.client.rest import ApiException

from api.common.naming import (
    app_slug,
    ecs_log_group_for,
    ecs_task_family_for,
    require_k8s_safe_slug,
)
from api.k8s.deployer import k8s_apis
from api.k8s.targets import (
    app_namespace,
    needs_platform_session,
    runs_on_kubernetes_objects,
)
from api.services.owner_only import (
    NotDeployedError,
    get_deployed_environment,
    get_owner_authorized_app,
)
from api.services.runtime_logs_cursor import decode_cursor, encode_cursor

logger = logging.getLogger(__name__)

MIN_WINDOW_MINUTES = 1
DEFAULT_WINDOW_MINUTES = 15
MAX_WINDOW_MINUTES = 60
MAX_EVENTS_PER_PAGE = 100
MAX_MESSAGE_BYTES = 4096
MAX_TOTAL_BYTES = 256 * 1024
MAX_ECS_TASKS = 10
MAX_EKS_PODS = 5
CALL_DEADLINE_SECONDS = 6.0
MAX_EMPTY_PAGES = 8
TRUNCATION_MARKER = "...[truncated]"
CONTAINERS = ("app", "proxy")

TASK_LIST_REFRESH_SECONDS = 10
MAX_STREAM_PAGES_PER_TICK = 3
STREAM_CALL_DEADLINE_SECONDS = 4.0
ECS_WATERMARK_LOOKBACK_MS = 10_000
MAX_SEEN_EVENT_IDS = 2_000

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


class UpstreamUnavailableError(Exception):
    pass


class UpstreamError(Exception):
    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.code = code


@dataclass
class LogsResult:
    events: list
    next_cursor: str | None
    container: str
    compute_type: str
    infra_id: uuid.UUID
    window_start_ms: int | None
    window_end_ms: int | None
    event_count: int
    total_bytes: int
    truncated: bool


@dataclass
class StreamContext:
    app: object
    infra: object
    container: str
    is_eks: bool
    compute_type: str
    ecs_client: object = None
    logs_client: object = None
    log_group: str | None = None
    stream_prefix: str | None = None
    container_name: str | None = None
    cluster_arn: str | None = None
    task_filter: dict | None = None
    task_ids: list = None
    task_ids_refreshed_at: float = 0.0
    ecs_seen: set = field(default_factory=set)
    k8s_cm: object = None
    k8s: object = None
    namespace: str | None = None
    pod_label: str | None = None
    pod_names: list = None
    pod_names_refreshed_at: float = 0.0
    eks_seen: set = field(default_factory=set)

    def close(self) -> None:
        if self.k8s_cm is not None:
            self.k8s_cm.__exit__(None, None, None)
            self.k8s_cm = None
            self.k8s = None


class RuntimeLogsService:
    def get_logs(self, *, user_id, app_id, container: str, minutes, cursor, previous: bool, actor=None) -> LogsResult:
        if container not in CONTAINERS:
            raise ValueError("container must be 'app' or 'proxy'")
        if cursor and minutes is not None:
            raise ValueError("cursor and minutes cannot be combined")

        app = get_owner_authorized_app(user_id, app_id, actor)
        infra = app.infrastructure
        is_eks = runs_on_kubernetes_objects(app)

        from api.runtimes.registry import real_runtime_for
        runtime = real_runtime_for(infra)
        if runtime is not None:
            if cursor or previous:
                raise ValueError("cursor and previous are not supported for this application")
            return runtime.logs(app, container=container, minutes=minutes)

        if is_eks and cursor:
            raise ValueError("cursor is not supported for Kubernetes applications")
        if not is_eks and previous:
            raise ValueError("previous is only supported for Kubernetes applications")

        if gate_mismatch(infra):
            raise UpstreamUnavailableError("AWS/Kubernetes access is misconfigured for this infrastructure")
        if not bool(getattr(infra, "is_mock", False)) and not infra.code:
            raise NotDeployedError("Infrastructure not authenticated with AWS")

        env = get_deployed_environment(app, infra)

        deadline = time.monotonic() + CALL_DEADLINE_SECONDS
        needs_session = not is_eks or needs_platform_session(infra)
        session = create_boto3_session(infra, config=_budget_config(deadline)) if needs_session else None

        if is_eks:
            return self._tail_eks(session, app, env, infra, container, minutes, previous, deadline)
        return self._tail_ecs(session, app, env, infra, container, minutes, cursor, user_id, deadline)

    def _tail_ecs(self, session, app, env, infra, container, minutes, cursor, user_id, deadline) -> LogsResult:
        slug = app_slug(app.name)
        family = ecs_task_family_for(app)
        log_group = ecs_log_group_for(app)
        task_filter = _ecs_task_filter(app, slug, family)

        if cursor:
            payload = decode_cursor(cursor, app_id=app.id, user_id=user_id, container=container)
            start_ms, end_ms, aws_token = payload["s"], payload["e"], payload["t"]
        else:
            end_ms = _now_ms()
            start_ms = end_ms - _clamp_minutes(minutes) * 60_000
            start_ms = max(start_ms, int(app.created_at.timestamp() * 1000))
            aws_token = None

        ecs = session.client("ecs", config=_budget_config(deadline))
        task_ids = self._ecs_task_ids(ecs, env.cluster_arn, task_filter, deadline)
        stream_prefix, container_name = _ecs_stream_parts(family, container)
        streams = [f"{stream_prefix}/{container_name}/{task_id}" for task_id in task_ids][:100]

        if not streams:
            return LogsResult(
                events=[], next_cursor=None, container=container, compute_type=infra.compute_type,
                infra_id=infra.id, window_start_ms=start_ms, window_end_ms=end_ms,
                event_count=0, total_bytes=0, truncated=False,
            )

        self._check_deadline(deadline)
        logs_client = session.client("logs", config=_budget_config(deadline))
        kwargs = {
            "logGroupName": log_group, "logStreamNames": streams,
            "startTime": start_ms, "endTime": end_ms, "limit": MAX_EVENTS_PER_PAGE,
        }
        if aws_token:
            kwargs["nextToken"] = aws_token
        response = {"events": []}
        for _ in range(MAX_EMPTY_PAGES):
            try:
                response = logs_client.filter_log_events(**kwargs)
            except logs_client.exceptions.ResourceNotFoundException:
                response = {"events": []}
                break
            except (ConnectTimeoutError, ReadTimeoutError) as e:
                raise UpstreamError("Timed out contacting the customer's account", code="Timeout") from e
            except ClientError as e:
                raise UpstreamError("Upstream call failed", code=_aws_error_code(e)) from e
            token = response.get("nextToken")
            if response.get("events") or not token or time.monotonic() >= deadline:
                break
            kwargs["nextToken"] = token

        events, total_bytes, truncated = _cap_events(response.get("events", []))
        next_cursor = None
        next_token = response.get("nextToken")
        if next_token:
            next_cursor = encode_cursor(
                app_id=app.id, user_id=user_id, container=container,
                start_ms=start_ms, end_ms=end_ms, aws_token=next_token,
            )

        return LogsResult(
            events=events, next_cursor=next_cursor, container=container, compute_type=infra.compute_type,
            infra_id=infra.id, window_start_ms=start_ms, window_end_ms=end_ms,
            event_count=len(events), total_bytes=total_bytes, truncated=truncated,
        )

    def _ecs_task_ids(self, ecs, cluster_arn, task_filter, deadline) -> list:
        self._check_deadline(deadline)
        task_arns = self._list_tasks(ecs, cluster_arn, task_filter, "RUNNING")

        remaining = MAX_ECS_TASKS - len(task_arns)
        if remaining > 0:
            self._check_deadline(deadline)
            stopped_arns = self._list_tasks(ecs, cluster_arn, task_filter, "STOPPED")
            if stopped_arns:
                self._check_deadline(deadline)
                task_arns = task_arns + self._newest_stopped(ecs, cluster_arn, stopped_arns[:MAX_ECS_TASKS], remaining)

        return [arn.rsplit("/", 1)[-1] for arn in task_arns][:MAX_ECS_TASKS]

    def _list_tasks(self, ecs, cluster_arn, task_filter, desired_status) -> list:
        try:
            response = ecs.list_tasks(cluster=cluster_arn, desiredStatus=desired_status, **task_filter)
        except (ConnectTimeoutError, ReadTimeoutError) as e:
            raise UpstreamError("Timed out contacting the customer's account", code="Timeout") from e
        except ClientError as e:
            raise UpstreamError("Upstream call failed", code=_aws_error_code(e)) from e
        return response.get("taskArns", [])

    def _newest_stopped(self, ecs, cluster_arn, stopped_arns, limit) -> list:
        try:
            response = ecs.describe_tasks(cluster=cluster_arn, tasks=stopped_arns)
        except (ConnectTimeoutError, ReadTimeoutError) as e:
            raise UpstreamError("Timed out contacting the customer's account", code="Timeout") from e
        except ClientError as e:
            raise UpstreamError("Upstream call failed", code=_aws_error_code(e)) from e
        tasks = sorted(
            response.get("tasks", []),
            key=lambda t: t.get("stoppedAt") or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        return [t["taskArn"] for t in tasks[:limit] if t.get("taskArn")]

    def _tail_eks(self, session, app, env, infra, container, minutes, previous, deadline) -> LogsResult:
        slug = require_k8s_safe_slug(app.name)
        namespace = app_namespace(app, slug)
        container_name = f"{slug}-app" if container == "app" else f"{slug}-nginx"
        window_seconds = _clamp_minutes(minutes) * 60
        end_ms = _now_ms()
        start_ms = end_ms - window_seconds * 1000

        events: list = []
        total_bytes = 0
        truncated = False
        with k8s_apis(session, infra, None, config=_budget_config(deadline), environment=env) as apis:
            self._check_deadline(deadline)
            try:
                pods = apis.core.list_namespaced_pod(
                    namespace, label_selector=f"app={slug}", _request_timeout=(2, 4),
                ).items
            except ApiException as e:
                raise UpstreamError("Upstream call failed", code=f"k8s-{e.status}") from e
            pods = pods[:MAX_EKS_PODS]
            for pod in pods:
                if total_bytes >= MAX_TOTAL_BYTES:
                    truncated = True
                    break
                self._check_deadline(deadline)
                try:
                    raw = apis.core.read_namespaced_pod_log(
                        pod.metadata.name, namespace, container=container_name,
                        tail_lines=500, limit_bytes=512 * 1024, since_seconds=window_seconds,
                        timestamps=True, previous=bool(previous), follow=False,
                        _request_timeout=(2, 4),
                    )
                except ApiException as e:
                    if e.status == 404:
                        continue
                    raise UpstreamError("Upstream call failed", code=f"k8s-{e.status}") from e
                lines, line_bytes, line_truncated = _cap_pod_log_lines(raw, MAX_TOTAL_BYTES - total_bytes)
                events.extend(lines)
                total_bytes += line_bytes
                truncated = truncated or line_truncated

        return LogsResult(
            events=events, next_cursor=None, container=container, compute_type=infra.compute_type,
            infra_id=infra.id, window_start_ms=start_ms, window_end_ms=end_ms,
            event_count=len(events), total_bytes=total_bytes, truncated=truncated,
        )

    def _check_deadline(self, deadline):
        if time.monotonic() > deadline:
            raise UpstreamError("Timed out contacting the customer's account", code="Timeout")

    def open_stream(self, *, user_id, app_id, container: str, actor=None) -> StreamContext:
        if container not in CONTAINERS:
            raise ValueError("container must be 'app' or 'proxy'")

        app = get_owner_authorized_app(user_id, app_id, actor)
        infra = app.infrastructure
        is_eks = runs_on_kubernetes_objects(app)

        from api.runtimes.registry import real_runtime_for
        runtime = real_runtime_for(infra)
        if runtime is not None:
            raise UpstreamUnavailableError(
                f"Live log streaming is not available for {runtime.label} applications yet; use recent logs."
            )

        if gate_mismatch(infra):
            raise UpstreamUnavailableError("AWS/Kubernetes access is misconfigured for this infrastructure")
        if not bool(getattr(infra, "is_mock", False)) and not infra.code:
            raise NotDeployedError("Infrastructure not authenticated with AWS")

        env = get_deployed_environment(app, infra)

        deadline = time.monotonic() + CALL_DEADLINE_SECONDS
        needs_session = not is_eks or needs_platform_session(infra)
        session = create_boto3_session(infra, config=_budget_config(deadline)) if needs_session else None

        ctx = StreamContext(
            app=app, infra=infra, container=container, is_eks=is_eks, compute_type=infra.compute_type,
        )
        if is_eks:
            slug = require_k8s_safe_slug(app.name)
            ctx.namespace = app_namespace(app, slug)
            ctx.pod_label = slug
            ctx.container_name = f"{slug}-app" if container == "app" else f"{slug}-nginx"
            cm = k8s_apis(session, infra, None, config=_budget_config(deadline), environment=env)
            try:
                ctx.k8s = cm.__enter__()
            except ApiException as e:
                raise UpstreamError("Upstream call failed", code=f"k8s-{e.status}") from e
            ctx.k8s_cm = cm
        else:
            slug = app_slug(app.name)
            family = ecs_task_family_for(app)
            ctx.log_group = ecs_log_group_for(app)
            ctx.stream_prefix, ctx.container_name = _ecs_stream_parts(family, container)
            ctx.cluster_arn = env.cluster_arn
            ctx.task_filter = _ecs_task_filter(app, slug, family)
            ctx.ecs_client = session.client("ecs", config=_budget_config(deadline))
            ctx.logs_client = session.client("logs", config=_budget_config(deadline))
        return ctx

    def tail_stream(self, ctx: StreamContext, watermark: dict | None):
        now_ms = _now_ms()
        if watermark is None:
            watermark = {"ts": now_ms, "ids": []}
        if ctx.is_eks:
            return self._tail_eks_stream(ctx, watermark, now_ms)
        return self._tail_ecs_stream(ctx, watermark, now_ms)

    def _tail_ecs_stream(self, ctx: StreamContext, watermark: dict, now_ms: int):
        if ctx.task_ids is None or now_ms - ctx.task_ids_refreshed_at >= TASK_LIST_REFRESH_SECONDS * 1000:
            deadline = time.monotonic() + STREAM_CALL_DEADLINE_SECONDS
            ctx.task_ids = self._ecs_task_ids(ctx.ecs_client, ctx.cluster_arn, ctx.task_filter, deadline)
            ctx.task_ids_refreshed_at = now_ms

        if not ctx.task_ids:
            return [], watermark
        streams = [f"{ctx.stream_prefix}/{ctx.container_name}/{t}" for t in ctx.task_ids][:100]

        deadline = time.monotonic() + STREAM_CALL_DEADLINE_SECONDS
        start_ms = max(0, watermark["ts"] - ECS_WATERMARK_LOOKBACK_MS)
        raw_events = []
        token = None
        for _ in range(MAX_STREAM_PAGES_PER_TICK):
            kwargs = {
                "logGroupName": ctx.log_group, "logStreamNames": streams,
                "startTime": start_ms, "endTime": now_ms, "limit": MAX_EVENTS_PER_PAGE,
            }
            if token:
                kwargs["nextToken"] = token
            try:
                response = ctx.logs_client.filter_log_events(**kwargs)
            except ctx.logs_client.exceptions.ResourceNotFoundException:
                response = {"events": []}
            except (ConnectTimeoutError, ReadTimeoutError) as e:
                raise UpstreamError("Timed out contacting the customer's account", code="Timeout") from e
            except ClientError as e:
                raise UpstreamError("Upstream call failed", code=_aws_error_code(e)) from e
            raw_events.extend(response.get("events", []))
            token = response.get("nextToken")
            if not token or time.monotonic() > deadline:
                break

        return _apply_watermark(ctx, raw_events, watermark)

    def _tail_eks_stream(self, ctx: StreamContext, watermark: dict, now_ms: int):
        if ctx.pod_names is None or now_ms - ctx.pod_names_refreshed_at >= TASK_LIST_REFRESH_SECONDS * 1000:
            try:
                pods = ctx.k8s.core.list_namespaced_pod(
                    ctx.namespace, label_selector=f"app={ctx.pod_label}", _request_timeout=(2, 4),
                ).items
            except ApiException as e:
                raise UpstreamError("Upstream call failed", code=f"k8s-{e.status}") from e
            ctx.pod_names = [p.metadata.name for p in pods[:MAX_EKS_PODS]]
            ctx.pod_names_refreshed_at = now_ms

        since_seconds = max(1, (now_ms - watermark["ts"]) // 1000 + 1)
        events_out: list = []
        total_bytes = 0
        for pod_name in ctx.pod_names:
            if total_bytes >= MAX_TOTAL_BYTES:
                break
            try:
                raw = ctx.k8s.core.read_namespaced_pod_log(
                    pod_name, ctx.namespace, container=ctx.container_name,
                    limit_bytes=512 * 1024, since_seconds=since_seconds,
                    timestamps=True, follow=False, _request_timeout=(2, 4),
                )
            except ApiException as e:
                if e.status == 404:
                    continue
                raise UpstreamError("Upstream call failed", code=f"k8s-{e.status}") from e
            lines, line_bytes, _ = _cap_pod_log_lines(raw, MAX_TOTAL_BYTES - total_bytes)
            for line in lines:
                key = f"{line['timestamp']}|{line['message']}"
                if key in ctx.eks_seen:
                    continue
                ctx.eks_seen.add(key)
                events_out.append(line)
            total_bytes += line_bytes

        if len(ctx.eks_seen) > 2000:
            ctx.eks_seen = set(list(ctx.eks_seen)[-1000:])

        return events_out, {"ts": now_ms, "ids": []}


def _ecs_task_filter(app, slug: str, family: str) -> dict:
    """Which ECS tasks hold an app's logs: a service's tasks, or a cron job's one-off tasks by family."""
    return {"family": family} if app.kind == "cron" else {"serviceName": f"{slug}-service"}


def _clamp_minutes(minutes) -> int:
    if minutes is None:
        return DEFAULT_WINDOW_MINUTES
    return max(MIN_WINDOW_MINUTES, min(MAX_WINDOW_MINUTES, int(minutes)))


def _now_ms() -> int:
    return int(time.time() * 1000)


_ERROR_CODE_RE = re.compile(r"[A-Za-z0-9.]{1,64}")


def _aws_error_code(exc: ClientError) -> str:
    code = exc.response.get("Error", {}).get("Code", "Unknown")
    return code if _ERROR_CODE_RE.fullmatch(code) else "Unknown"


def _ecs_stream_parts(family: str, container: str) -> tuple:
    if container == "app":
        return "app", family
    return "nginx", f"{family}-nginx"


_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_UNSAFE_CODEPOINTS = (
    list(range(0x09)) + list(range(0x0B, 0x20)) + [0x7F]
    + list(range(0x202A, 0x202F))
    + list(range(0x2066, 0x206A))
)
_UNSAFE_CHAR_RE = re.compile("[" + "".join(chr(c) for c in _UNSAFE_CODEPOINTS) + "]")


def _sanitize_message(message: str) -> str:
    message = _ANSI_ESCAPE_RE.sub("", message)
    return _UNSAFE_CHAR_RE.sub("�", message)


def _truncate_message(message: str) -> tuple:
    message = _sanitize_message(message)
    raw = message.encode("utf-8", "replace")
    if len(raw) <= MAX_MESSAGE_BYTES:
        return message, False
    return raw[:MAX_MESSAGE_BYTES].decode("utf-8", "ignore") + TRUNCATION_MARKER, True


def _apply_watermark(ctx: "StreamContext", raw_events: list, watermark: dict) -> tuple:
    seen = ctx.ecs_seen
    seen.update(watermark.get("ids", ()))

    fresh = []
    newest_ts = watermark["ts"]
    for ev in sorted(raw_events, key=lambda e: e.get("timestamp", 0)):
        event_id = ev.get("eventId")
        if event_id is not None:
            if event_id in seen:
                continue
            seen.add(event_id)
        fresh.append(ev)
        newest_ts = max(newest_ts, ev.get("timestamp", 0))

    if len(seen) > MAX_SEEN_EVENT_IDS:
        ctx.ecs_seen = set(list(seen)[-(MAX_SEEN_EVENT_IDS // 2):])

    seed_ids = list(seen)[-200:]
    if not fresh:
        return [], {"ts": newest_ts, "ids": seed_ids}

    events_out, _, _ = _cap_events(fresh)
    return events_out, {"ts": newest_ts, "ids": seed_ids}


def _cap_events(raw_events: list) -> tuple:
    events = []
    total_bytes = 0
    truncated = False
    for event in sorted(raw_events, key=lambda e: e.get("timestamp", 0)):
        if total_bytes >= MAX_TOTAL_BYTES:
            truncated = True
            break
        message, was_truncated = _truncate_message(event.get("message", ""))
        truncated = truncated or was_truncated
        total_bytes += len(message.encode("utf-8", "replace"))
        events.append({
            "timestamp": datetime.fromtimestamp(event.get("timestamp", 0) / 1000, tz=timezone.utc).isoformat(),
            "message": message,
        })
    return events, total_bytes, truncated


def _cap_pod_log_lines(raw: str, budget_bytes: int) -> tuple:
    lines = []
    total_bytes = 0
    truncated = False
    for line in (raw or "").splitlines():
        if total_bytes >= budget_bytes:
            truncated = True
            break
        timestamp, _, message = line.partition(" ")
        message, was_truncated = _truncate_message(message)
        truncated = truncated or was_truncated
        total_bytes += len(message.encode("utf-8", "replace"))
        lines.append({"timestamp": timestamp, "message": message})
    return lines, total_bytes, truncated
