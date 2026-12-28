import logging

from api.cloud_providers.teardown import TeardownOptions, TeardownUnavailable
from api.models.environment import Environment
from api.models.infrastructure import Infrastructure
from api.models.nuke_run import NukeRun, initial_steps
from api.services.infra_queue import InfraQueue
from api.services.infrastructure import InfrastructureService
from api.services.infrastructure_permissions import InfrastructurePermissions
from api.services.org_authz import (
    Capability,
    find_infra_with_capability,
    orgs_enabled,
)
from api.services.teardown_orchestrator import plan as teardown_plan
from django.db import transaction

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("audit.nuke")

_IN_FLIGHT_STATUSES = ("PENDING", "RUNNING")


def _serialize(run: NukeRun) -> dict:
    return {
        "infrastructure_id": str(run.infrastructure_id),
        "status": run.status,
        "phase": run.phase,
        "provider": run.provider,
        "options": run.options,
        "steps": run.steps,
        "leftovers": run.leftovers,
        "resources": run.resources,
        "report": run.report,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }


class NukeService:
    def __init__(self):
        self.infra_service = InfrastructureService()
        self.repo = self.infra_service.repo

    def _authorized_infra(self, user_id, infra_id, actor):
        if orgs_enabled():
            return find_infra_with_capability(actor, infra_id, Capability.DELETE_INFRASTRUCTURE)
        infra = self.repo.get_by_id(user_id, infra_id)
        if infra and not InfrastructurePermissions.can_delete_infrastructure(infra, user_id):
            raise PermissionError("Only the infrastructure owner can delete it")
        return infra

    def plan(self, user_id, infra_id, retain_snapshots: bool = False, actor=None) -> dict | None:
        """Dry run: the checklist of everything a run would delete. Never mutates."""
        infra = self._authorized_infra(user_id, infra_id, actor)
        if not infra:
            return None
        port = self._port(infra, retain_snapshots)
        try:
            result = teardown_plan(infra, TeardownOptions(retain_snapshots=retain_snapshots))
        except TeardownUnavailable as e:
            raise ValueError(str(e)) from e
        result["legacy"] = port.legacy_nuke
        if port.legacy_nuke:
            # The recorded inventory has no row for the NAT gateway or the public IPs, which are most
            # of an idle AWS environment's bill: give the dialog the same per-day estimate the
            # infrastructure page shows, so it never says $0.00 for an environment that bills.
            result["estimate"] = self._estimate(infra)
        return result

    @staticmethod
    def _estimate(infra):
        from api.services.cost_hints import infra_estimate

        try:
            return infra_estimate(infra)
        except Exception:
            logger.warning("nuke plan: cost estimate unavailable for %s", infra.id, exc_info=True)
            return None

    @staticmethod
    def _port(infra, retain_snapshots: bool):
        from api.cloud_providers.registry import adapter_for

        port = adapter_for(infra.cloud_provider).teardown(infra)
        if not port.available:
            raise ValueError(port.message)
        if retain_snapshots and not port.supports_retained_snapshots:
            raise ValueError("Keeping database snapshots is not supported for this infrastructure yet.")
        return port

    def start_nuke(self, user_id, infra_id, confirm_name: str, actor=None, retain_snapshots: bool = False) -> dict | None:
        if orgs_enabled():
            infra = find_infra_with_capability(actor, infra_id, Capability.DELETE_INFRASTRUCTURE)
            if not infra:
                return None
        else:
            infra = self.repo.get_by_id(user_id, infra_id)
            if not infra:
                return None
            if not InfrastructurePermissions.can_delete_infrastructure(infra, user_id):
                raise PermissionError("Only the infrastructure owner can nuke it")
        if infra.exited_at is not None:
            raise ValueError("This infrastructure has exited and can no longer be nuked.")
        if not confirm_name or confirm_name != infra.name:
            raise ValueError("confirm_name does not match the infrastructure's name.")
        return self.begin(infra, user_id, retain_snapshots=retain_snapshots, reason="user")

    def begin(self, infra, user_id, retain_snapshots: bool = False, reason: str = "user") -> dict:
        """Start (or resume) a run once the caller is authorized: the user path above, or the TTL
        sweep for an expired trial infrastructure (reason="ttl_expired")."""
        infra_id = infra.id
        confirm_name = infra.name
        self._port(infra, retain_snapshots)
        options = {"retain_snapshots": bool(retain_snapshots)}

        env = Environment.objects.filter(infrastructure_id=infra_id).first()
        if env and env.status in ('PROVISIONING', 'UPDATING', 'DESTROYING'):
            raise ValueError(f"Cannot nuke while status is {env.status}. Wait for the operation to complete.")

        existing = NukeRun.objects.filter(infrastructure_id=infra_id).order_by('-created_at').first()
        if existing and existing.status in _IN_FLIGHT_STATUSES:
            raise ValueError("A nuke run is already in progress for this infrastructure.")

        with transaction.atomic():
            if existing and existing.status == 'FAILED':
                run = existing
                run.status = 'PENDING'
                run.confirm_name = confirm_name
                run.finished_at = None
                run.leftovers = []
                run.options = options
                run.save(update_fields=['status', 'confirm_name', 'finished_at', 'leftovers', 'options', 'updated_at'])
            else:
                run = NukeRun.objects.create(
                    infrastructure_id=infra_id,
                    infrastructure_name=infra.name,
                    user_id=user_id,
                    confirm_name=confirm_name,
                    status='PENDING',
                    provider=infra.cloud_provider,
                    options=options,
                    steps=[] if not self._port(infra, retain_snapshots).legacy_nuke else initial_steps(),
                )
            if env:
                env.status = 'DESTROYING'
                env.save(update_fields=['status'])
            else:
                Environment.objects.create(infrastructure=infra, status='DESTROYING')

        InfraQueue.enqueue_nuke(str(infra_id))
        audit_logger.info("nuke started", extra={
            "infrastructure_id": str(infra_id), "user_id": str(user_id), "nuke_run_id": str(run.id),
            "reason": reason,
        })
        return _serialize(run)

    def get_status(self, user_id, infra_id, actor=None) -> dict | None:
        run = NukeRun.objects.filter(infrastructure_id=infra_id).order_by('-created_at').first()
        if orgs_enabled():
            return self._get_status_org_scoped(run, user_id, infra_id, actor)
        infra = self.repo.get_by_id(user_id, infra_id)
        if not run:
            return None
        if infra:
            if not InfrastructurePermissions.can_delete_infrastructure(infra, user_id):
                raise PermissionError("Only the infrastructure owner can view its nuke status")
        elif str(run.user_id) != str(user_id):
            return None
        return _serialize(run)

    @staticmethod
    def _get_status_org_scoped(run, user_id, infra_id, actor) -> dict | None:
        if not run:
            return None
        if Infrastructure.objects.filter(id=infra_id).exists():
            if find_infra_with_capability(actor, infra_id, Capability.DELETE_INFRASTRUCTURE) is None:
                return None
        elif str(run.user_id) != str(user_id):
            return None
        return _serialize(run)

    def issue_report_token(self, user_id, infra_id, origin=None, actor=None) -> dict | None:
        """Owner-only, same check as the status: a fresh token for the customer-run verifier."""
        from api.services.customer_report import issue_token

        if self.get_status(user_id, infra_id, actor=actor) is None:
            return None
        run = NukeRun.objects.filter(infrastructure_id=infra_id).order_by('-created_at').first()
        return issue_token(run, origin)
