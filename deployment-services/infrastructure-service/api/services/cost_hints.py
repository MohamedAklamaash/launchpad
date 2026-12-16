"""Cost hints from the price data (shared/cloud_prices.json): what an infrastructure costs per day
while it exists, and whether it has sat idle. Estimates; the customer's bill is the truth."""
import logging
from datetime import datetime

from api.models.application import Application
from api.models.database import Database
from django.conf import settings
from django.utils import timezone
from shared.cloud_prices import estimate

logger = logging.getLogger(__name__)


def _apps(infra):
    return [
        (app.name, float(app.alloted_cpu or 0), float(app.alloted_memory or 0))
        for app in Application.objects.filter(infrastructure_id=str(infra.id)).order_by("name")
    ]


def _databases(infra):
    return [
        (db.engine, db.instance_class)
        for db in Database.objects.filter(environment__infrastructure_id=infra.id).exclude(status="DELETED")
    ]


def infra_estimate(infra) -> dict:
    return estimate(infra.cloud_provider, infra.compute_type, _databases(infra), _apps(infra))


def _last_deploys(infra) -> list:
    from api.services.application_mirror import fetch_upstream_applications

    try:
        rows = fetch_upstream_applications(str(infra.id))
    except Exception:
        logger.warning("cost hints: application-service unreachable for %s", infra.id, exc_info=True)
        return []
    return [datetime.fromisoformat(r["last_deployed_at"]) for r in rows if r.get("last_deployed_at")]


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
    cost = infra_estimate(infra)
    return {"infrastructure_id": str(infra.id), "estimate": cost, "idle": idle_hint(infra, cost, _last_deploys(infra))}


def running_costs(infras) -> dict:
    """The Overview's 'what is still running and what it costs per day'. Idle is not computed here
    (one application-service call per infrastructure); the infrastructure page shows it."""
    rows = []
    for infra in infras:
        if getattr(infra, "exited_at", None) is not None:
            continue
        cost = infra_estimate(infra)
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
