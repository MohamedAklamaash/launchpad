"""Keeps the Application mirror honest when application events go missing.

The mirror is fed by the infrastructure-service.application-events consumer. A missed
application.deleted (a dead consumer, a lost message) used to leave a stale row that blocked
infrastructure delete forever, and a missed application.created would let an infrastructure
with a live app be deleted. Infrastructure delete therefore reconciles against
application-service first, and the worker reconciles every mirror periodically."""

import logging
from dataclasses import dataclass

from api.models import Application
from django.conf import settings
from django.db import transaction
from shared.resilience import ResilientHttpClient

logger = logging.getLogger(__name__)

MIRROR_PATH = "/api/v1/internal/applications/mirror/"


class ApplicationMirrorUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class ReconcileResult:
    upstream: int
    added: int
    removed: int


def fetch_upstream_applications(infrastructure_id=None, infrastructure_ids=None) -> list[dict]:
    client = ResilientHttpClient(
        name="ApplicationServiceMirrorClient", base_url=settings.APPLICATION_SERVICE_URL, timeout=10,
    )
    params = {"infrastructure_id": str(infrastructure_id)} if infrastructure_id else {}
    if infrastructure_ids:
        params["infrastructure_ids"] = ",".join(str(i) for i in infrastructure_ids)
    params = params or None
    try:
        response = client.get(MIRROR_PATH, params=params, headers={"X-INTERNAL-TOKEN": settings.INTERNAL_AUTH_TOKEN})
    except Exception as exc:
        raise ApplicationMirrorUnavailable(f"application-service unreachable: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise ApplicationMirrorUnavailable(f"application-service answered HTTP {response.status_code}")
    try:
        return list(response.json()["applications"])
    except (ValueError, KeyError, TypeError) as exc:
        raise ApplicationMirrorUnavailable("application-service sent an unreadable application list") from exc


def _defaults(row: dict) -> dict:
    return {
        "infrastructure_id": row["infrastructure_id"],
        "name": row["name"],
        "user_id": row["user_id"],
        "alloted_cpu": row.get("alloted_cpu") or 0.0,
        "alloted_memory": row.get("alloted_memory") or 0.0,
    }


def reconcile(infrastructure_id=None) -> ReconcileResult:
    """Make the mirror (one infrastructure's, or all of it) match application-service.

    Only rows that were already in the mirror before the upstream read are removed, so an
    application.created consumed while the read is in flight is not undone."""
    scope = Application.objects.all()
    if infrastructure_id:
        scope = scope.filter(infrastructure_id=str(infrastructure_id))
    before = {str(i) for i in scope.values_list("id", flat=True)}
    upstream = fetch_upstream_applications(infrastructure_id)
    upstream_ids = {row["id"] for row in upstream}

    stale = before - upstream_ids
    missing = [row for row in upstream if row["id"] not in before]
    with transaction.atomic():
        if stale:
            Application.objects.filter(id__in=stale).delete()
        for row in upstream:
            Application.objects.update_or_create(id=row["id"], defaults=_defaults(row))
    if stale or missing:
        logger.warning(
            "Application mirror drifted from application-service%s: removed %d stale, added %d missing. "
            "Check the infrastructure-service.application-events consumer (RUNBOOK §8b).",
            f" for infrastructure {infrastructure_id}" if infrastructure_id else "", len(stale), len(missing),
        )
    return ReconcileResult(upstream=len(upstream), added=len(missing), removed=len(stale))
