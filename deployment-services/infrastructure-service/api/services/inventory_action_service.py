"""Safe actions on resources the inventory already discovers: who may act, the audit row, the
snapshot invalidation. The provider work is the ActionPort's (api/cloud_providers/actions.py);
nothing here names a provider or a resource type."""
import logging
import uuid
from dataclasses import replace
from datetime import UTC, datetime

from api.cloud_providers.actions import (
    ActionError,
    ActionGrantMissing,
    ActionInvalid,
    ActionNotSupported,
    ActionRefused,
    ActionRequest,
    ActionResult,
)
from api.cloud_providers.adapters.base import ProvisioningUnavailable
from api.cloud_providers.discovery import Inventory
from api.cloud_providers.registry import adapter_for
from api.models.cloud_action_event import CloudActionEvent
from api.models.discovery_snapshot import DiscoverySnapshot
from api.models.infrastructure import Infrastructure
from api.services.discovery_service import InfrastructureNotConnectedError
from api.services.org_authz import (
    INSUFFICIENT_ROLE_MESSAGE,
    Capability,
    get_infra_with_capability,
    orgs_enabled,
    require_org_capability,
)
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from shared.mode import DEMO_INFRASTRUCTURE_MESSAGE, is_production_deploy

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("audit.cloud_actions")

STALE = datetime(1970, 1, 1, tzinfo=UTC)
MAX_FIELD = 256


def _infra_for_action(user, infra_id) -> tuple[Infrastructure, str]:
    """The infrastructure and the caller's role. Owners and admins only; a viewer who can see it
    gets a 403, someone who cannot gets the same 404 as an unknown id."""
    if orgs_enabled():
        infra = get_infra_with_capability(user, infra_id, Capability.CLOUD_ACTIONS)
        return infra, require_org_capability(user, infra, Capability.CLOUD_ACTIONS)
    try:
        uuid.UUID(str(infra_id))
    except (TypeError, ValueError):
        raise LookupError("Infrastructure not found") from None
    infra = Infrastructure.objects.filter(id=infra_id).first()
    if infra is None:
        raise LookupError("Infrastructure not found")
    if str(infra.user_id) == str(user.id):
        return infra, "owner"
    if infra.invited_users.filter(id=user.id).exists():
        raise PermissionError(INSUFFICIENT_ROLE_MESSAGE)
    raise LookupError("Infrastructure not found")


def can_act(user, infra) -> bool:
    if orgs_enabled():
        from api.services.org_authz import has_org_capability

        return has_org_capability(user, infra, Capability.CLOUD_ACTIONS)
    return str(infra.user_id) == str(user.id)


def _port_for(infra):
    adapter = adapter_for(infra.cloud_provider)
    port = adapter.action_port() if adapter is not None else None
    if port is None:
        raise ActionNotSupported(
            f"Changing existing resources is not available for {adapter.label if adapter else infra.cloud_provider} yet."
        )
    return adapter, port


def _find_item(infra, resource_id, kind):
    """The row the user clicked, from any snapshot of this infrastructure (fresh or not): actions
    apply only to resources the inventory has shown."""
    for snapshot in DiscoverySnapshot.objects.filter(infrastructure=infra):
        inventory = Inventory.from_dict(snapshot.payload)
        for section in inventory.sections:
            for item in section.items:
                if item.id == resource_id and item.kind == kind:
                    return item
    return None


def _record(infra, user, role, request: ActionRequest, *, outcome, message, code="", name="", simulated=False):
    detail = {}
    if request.action == "tags":
        detail = {"set": request.tags_set, "remove": list(request.tags_remove)}
    CloudActionEvent.objects.create(
        infrastructure=infra, infrastructure_id_text=str(infra.id), actor_id=str(user.id), actor_role=role or "",
        action=request.action, kind=request.kind, resource_id=request.resource_id, resource_name=(name or "")[:MAX_FIELD],
        region=request.region or "", detail=detail, outcome=outcome, code=code, message=message[:1000], simulated=simulated,
    )
    audit_logger.info("inventory action", extra={
        "infrastructure_id": str(infra.id), "actor_id": str(user.id), "role": role, "action": request.action,
        "kind": request.kind, "resource_id": request.resource_id, "region": request.region, "outcome": outcome,
        "code": code,
    })


def _invalidate(infra):
    """The cloud has changed: mark every snapshot stale, keeping its rows, so the next ordinary
    read of the inventory goes to the account, without spending the refresh budget."""
    DiscoverySnapshot.objects.filter(infrastructure=infra).update(fetched_at=STALE)


def _apply_to_snapshots(infra, port, request: ActionRequest):
    """Demo deployments: write the action's effect into the cached rows and keep them fresh."""
    now = timezone.now()
    for snapshot in DiscoverySnapshot.objects.filter(infrastructure=infra):
        inventory = Inventory.from_dict(snapshot.payload)
        sections = []
        for section in inventory.sections:
            items = []
            for item in section.items:
                if item.id == request.resource_id and item.kind == request.kind:
                    changed = port.demo_effect(item, request)
                    if changed is not None:
                        items.append(changed)
                else:
                    items.append(item)
            sections.append(replace(section, items=tuple(items)))
        payload = replace(inventory, sections=tuple(sections)).to_dict()
        DiscoverySnapshot.objects.filter(pk=snapshot.pk).update(payload=payload, fetched_at=now)


def _check_connected(infra):
    if infra.is_mock and is_production_deploy():
        raise InfrastructureNotConnectedError(DEMO_INFRASTRUCTURE_MESSAGE)
    if not infra.is_cloud_authenticated:
        raise InfrastructureNotConnectedError(
            "Connect this infrastructure first: run the onboarding command from the infrastructure page."
        )


def parse_request(payload) -> ActionRequest:
    if not isinstance(payload, dict):
        raise ActionInvalid("The request body must be a JSON object.")
    required = {k: str(payload.get(k) or "").strip() for k in ("action", "kind", "resource_id")}
    missing = [k for k, v in required.items() if not v]
    if missing:
        raise ActionInvalid(f"{', '.join(missing)} is required.")
    tags = payload.get("tags") or {}
    remove = payload.get("remove_tags") or []
    return ActionRequest(
        action=required["action"], kind=required["kind"], resource_id=required["resource_id"],
        region=str(payload.get("region") or "").strip() or None, confirm_name=str(payload.get("confirm_name") or ""),
        tags_set=tags, tags_remove=tuple(remove) if isinstance(remove, (list, tuple)) else remove,
    )


def perform(user, infra_id, payload) -> dict:
    infra, role = _infra_for_action(user, infra_id)
    adapter, port = _port_for(infra)
    _check_connected(infra)
    request = parse_request(payload)
    simulated = bool(infra.is_mock or settings.DEMO_MODE)
    item = _find_item(infra, request.resource_id, request.kind)
    if item is None:
        raise ActionRefused(
            "Launchpad has not listed that resource in this account. Refresh Your cloud and try again.", code="not_listed",
        )
    if request.region is None:
        request = replace(request, region=item.region if item.region and item.region != "global" else None)
    try:
        request = port.check_request(request, item)
        if simulated:
            result = ActionResult(
                "done", f"{item.name}: {request.action} done (simulated).", item.name,
            )
            _apply_to_snapshots(infra, port, request)
        else:
            try:
                credentials = adapter.action_credentials(infra)
            except ProvisioningUnavailable as e:
                raise ActionNotSupported(str(e)) from e
            except Exception as e:
                logger.warning("actions: could not open a session for infra %s: %s", infra.id, type(e).__name__)
                raise ActionError(
                    f"Launchpad could not open a session in your {adapter.label} account. "
                    "Check the connection on the infrastructure page, then try again."
                ) from e
            result = port.perform(credentials, request)
            with transaction.atomic():
                _invalidate(infra)
    except ActionError as e:
        outcome = "denied" if isinstance(e, ActionGrantMissing) else "refused" if isinstance(e, (ActionRefused, ActionInvalid)) else "failed"
        _record(infra, user, role, request, outcome=outcome, message=str(e), code=e.code, name=item.name, simulated=simulated)
        raise
    except Exception:
        _record(infra, user, role, request, outcome="failed", message="unexpected error", code="action_failed",
                name=item.name, simulated=simulated)
        logger.exception("inventory action failed for infra %s", infra.id)
        raise ActionError("That did not work. Launchpad could not complete the action. Try again in a minute.") from None
    _record(infra, user, role, request, outcome=result.outcome, message=result.message, name=result.name or item.name,
            simulated=simulated)
    return {
        "outcome": result.outcome, "message": result.message, "name": result.name or item.name,
        "status": result.status, "action": request.action, "resource_id": request.resource_id,
        "simulated": simulated,
    }


def action_catalog(port) -> list:
    return [spec.to_dict() for spec in port.catalog()]
