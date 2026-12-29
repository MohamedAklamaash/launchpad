from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

HEALTHY = "healthy"
DEGRADED = "degraded"
UNHEALTHY = "unhealthy"
SLEEPING = "sleeping"
DEPLOYING = "deploying"
NOT_DEPLOYED = "not_deployed"

PROBE_STATES = (HEALTHY, DEGRADED, UNHEALTHY)
DEPLOYING_STATUSES = ("BUILDING", "PUSHING_IMAGE", "DEPLOYING")

SIGNAL_WINDOW = timedelta(minutes=10)
ERROR_RATE_DEGRADED = 0.5
ERROR_RATE_MIN_REQUESTS = 20

UNPROBED_REASON = "Running; this target reports no health checks yet"

REASONS = {
    HEALTHY: "Running with no problems detected",
    DEGRADED: "Running, but some capacity or requests are failing",
    UNHEALTHY: "No healthy targets are serving traffic",
    SLEEPING: "Asleep; wake it to serve traffic",
    DEPLOYING: "A deploy is in progress",
    NOT_DEPLOYED: "Not deployed yet",
}
FAILED_REASON = "The last deploy failed"


@dataclass(frozen=True)
class Health:
    state: str
    reason: str


def derive_health(*, status: str, is_sleeping: bool, probe_state: str = "") -> Health:
    if is_sleeping or status == "SLEEPING":
        return Health(SLEEPING, REASONS[SLEEPING])
    if status in DEPLOYING_STATUSES:
        return Health(DEPLOYING, REASONS[DEPLOYING])
    if status == "FAILED":
        return Health(UNHEALTHY, FAILED_REASON)
    if status != "ACTIVE":
        return Health(NOT_DEPLOYED, REASONS[NOT_DEPLOYED])
    if probe_state not in PROBE_STATES:
        return Health(HEALTHY, UNPROBED_REASON)
    return Health(probe_state, REASONS[probe_state])


def classify_probe(*, healthy_targets: float | None, desired_count: int,
                   requests: float | None, errors_5xx: float | None) -> str | None:
    """None when the compute reports no load-balancer signal: health then rests on deploy status alone."""
    if healthy_targets is None:
        return None
    if healthy_targets < 1:
        return UNHEALTHY
    if healthy_targets < max(desired_count, 1):
        return DEGRADED
    if requests and requests >= ERROR_RATE_MIN_REQUESTS and (errors_5xx or 0) / requests >= ERROR_RATE_DEGRADED:
        return DEGRADED
    return HEALTHY


def recent(points: list, now: datetime) -> list:
    cutoff = now - SIGNAL_WINDOW
    return [p["v"] for p in points if datetime.fromisoformat(p["t"]) >= cutoff]


def probe_from_series(series: dict, desired_count: int, now: datetime | None = None) -> str | None:
    now = now or datetime.now(timezone.utc)
    healthy = recent(series.get("healthy_targets") or [], now)
    if not healthy:
        return None
    requests = recent(series.get("request_count") or [], now)
    errors = recent(series.get("http_5xx") or [], now)
    return classify_probe(
        healthy_targets=min(healthy[-3:]), desired_count=desired_count,
        requests=sum(requests) if requests else None, errors_5xx=sum(errors) if errors else None,
    )


def health_fields(app) -> dict:
    health = derive_health(status=app.status, is_sleeping=app.is_sleeping, probe_state=app.health_state)
    return {"health_state": health.state, "health_reason": health.reason}
