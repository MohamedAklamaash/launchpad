"""Cost hints from the price data (shared/cloud_prices.json): what an infrastructure costs per day
while it exists, and whether it has sat idle. Estimates; the customer's bill is the truth."""
import logging
from datetime import datetime

from api.models.application import Application
from api.models.database import Database
from django.conf import settings
from django.utils import timezone
from shared.cloud_prices import NOT_DEPLOYED, RUNNING, SLEEPING, AppUsage, estimate

logger = logging.getLogger(__name__)


def _usage_from_mirror(infra) -> list:
    return [
        AppUsage(id=str(app.id), name=app.name, vcpu=float(app.alloted_cpu or 0), memory_gb=float(app.alloted_memory or 0))
        for app in Application.objects.filter(infrastructure_id=str(infra.id)).order_by("name")
    ]


def _state(row: dict) -> str:
    if row.get("status") == "CREATED":
        return NOT_DEPLOYED
    return SLEEPING if row.get("is_sleeping") or row.get("status") == "SLEEPING" else RUNNING


def _usage_from_rows(rows: list) -> list:
    return [
        AppUsage(
            id=row["id"], name=row["name"], vcpu=float(row.get("alloted_cpu") or 0),
            memory_gb=float(row.get("alloted_memory") or 0), machine_size=row.get("machine_size") or "",
            state=_state(row), kind=row.get("kind") or "web",
            runs_per_day=row.get("runs_per_day"), timeout_seconds=row.get("timeout_seconds"),
        )
        for row in sorted(rows, key=lambda r: r["name"])
    ]


def _databases(infra):
    return [
        (db.engine, db.instance_class)
        for db in Database.objects.filter(environment__infrastructure_id=infra.id).exclude(status="DELETED")
    ]


def infra_estimate(infra, rows=None) -> dict:
    """rows: this infrastructure's applications from application-service (state, machine size); the
    local mirror stands in when it was unreachable and every app is then assumed to be running."""
    apps = _usage_from_mirror(infra) if rows is None else _usage_from_rows(rows)
    return estimate(infra.cloud_provider, infra.compute_type, _databases(infra), apps, region=infra.region)


def _upstream_rows(**filters):
    from api.services.application_mirror import fetch_upstream_applications

    try:
        return fetch_upstream_applications(**filters)
    except Exception:
        logger.warning("cost hints: application-service unreachable", exc_info=True)
        return None


def _last_deploys(rows) -> list:
    return [datetime.fromisoformat(r["last_deployed_at"]) for r in rows or [] if r.get("last_deployed_at")]


def idle_hint(infra, cost: dict, last_deploys=None) -> dict:
    env = infra.environments.first()
    candidates = [infra.created_at, getattr(env, "first_activated_at", None), *(last_deploys or [])]
    last_activity = max(c for c in candidates if c is not None)
    idle_days = (timezone.now() - last_activity).days
    threshold = getattr(settings, "IDLE_HINT_DAYS", 7)
    return {
        # A demo (simulated) infrastructure costs nothing real, so it is never flagged.
        "idle": threshold > 0 and idle_days >= threshold and cost["usd_per_day"] > 0 and not infra.is_mock,
        "idle_days": idle_days,
        "threshold_days": threshold,
        "last_activity_at": last_activity.isoformat(),
        "basis": "deploys",
    }


def cost_hints(infra) -> dict:
    rows = _upstream_rows(infrastructure_id=infra.id)
    cost = infra_estimate(infra, rows)
    return {"infrastructure_id": str(infra.id), "estimate": cost, "idle": idle_hint(infra, cost, _last_deploys(rows))}


UPSTREAM_BATCH = 50


def _rows_by_infrastructure(infras) -> dict:
    ids = [str(i.id) for i in infras]
    grouped = {i: [] for i in ids}
    for start in range(0, len(ids), UPSTREAM_BATCH):
        rows = _upstream_rows(infrastructure_ids=ids[start:start + UPSTREAM_BATCH])
        if rows is None:
            for i in ids[start:start + UPSTREAM_BATCH]:
                grouped[i] = None
            continue
        for row in rows:
            grouped[row["infrastructure_id"]].append(row)
    return grouped


def running_costs(infras) -> dict:
    """The Overview's 'what is still running and what it costs per day'. Idle is not computed here;
    the infrastructure page shows it."""
    infras = [i for i in infras if getattr(i, "exited_at", None) is None]
    rows_by_infra = _rows_by_infrastructure(infras)
    rows = []
    for infra in infras:
        cost = infra_estimate(infra, rows_by_infra[str(infra.id)])
        rows.append({
            "infrastructure_id": str(infra.id), "name": infra.name, "provider": infra.cloud_provider,
            "compute_type": infra.compute_type, "simulated": bool(infra.is_mock),
            "usd_per_day": cost["usd_per_day"],
        })
    rows.sort(key=lambda r: -r["usd_per_day"])
    real = [r for r in rows if not r["simulated"]]
    total = round(sum(r["usd_per_day"] for r in real), 2)
    return {
        "infrastructures": rows,
        "usd_per_day": total,
        "usd_per_month": round(total * 30, 2),
        "as_of": timezone.now().isoformat(),
    }
