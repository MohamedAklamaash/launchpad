import logging

from api.cloud_providers.aws.teardown.nuke import (
    CUSTOM_DOMAIN_TEARDOWN_POLL_SECONDS,
    CUSTOM_DOMAIN_TEARDOWN_TIMEOUT_SECONDS,
    GLOBAL_EDGE_REGION,
    _cleanup_database_snapshots,
    _cleanup_out_of_terraform_leftovers,
    _custom_domain_leftovers,
    _delete_app_security_group,
    _iam_role_exists,
    _is_deleted_tombstone,
    _nuke_applications,
    _NukeContext,
    _own_state_leftovers,
    _run_terraform_teardown,
    _snapshot_exists,
    _tagged_leftovers,
    _teardown_custom_domains,
    _untagged_leftovers,
    _verify_nothing_left,
)
from api.models.environment import Environment
from api.models.infrastructure import Infrastructure
from api.models.nuke_run import NukeRun
from api.services.notification import NotificationService
from api.services.nuke_deployment_role import (
    _cfn_console_url,
    _cfn_last_infra_detail,
    _manage_deployment_role,
)
from api.services.nuke_errors import (
    PolicyRefreshRequiredForNuke,
)
from api.services.nuke_leftovers import (
    _delete_cluster_log_groups,
    _delete_tagged_task_definitions,
)
from api.services.nuke_state_backend import _manage_state_backend
from api.services.terraform_worker import _capped_error
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

__all__ = (
    "CUSTOM_DOMAIN_TEARDOWN_POLL_SECONDS",
    "CUSTOM_DOMAIN_TEARDOWN_TIMEOUT_SECONDS",
    "GLOBAL_EDGE_REGION",
    "NukeWorker",
    "PolicyRefreshRequiredForNuke",
    "_NukeContext",
    "_cfn_console_url",
    "_cfn_last_infra_detail",
    "_cleanup_database_snapshots",
    "_cleanup_out_of_terraform_leftovers",
    "_custom_domain_leftovers",
    "_delete_app_security_group",
    "_delete_cluster_log_groups",
    "_delete_tagged_task_definitions",
    "_iam_role_exists",
    "_is_deleted_tombstone",
    "_manage_deployment_role",
    "_manage_state_backend",
    "_nuke_applications",
    "_own_state_leftovers",
    "_run_terraform_teardown",
    "_snapshot_exists",
    "_tagged_leftovers",
    "_teardown_custom_domains",
    "_untagged_leftovers",
    "_verify_nothing_left",
)
audit_logger = logging.getLogger("audit.nuke")


def _park_environment_error(infra_id: str, message: str) -> None:
    Environment.objects.filter(infrastructure_id=infra_id).update(
        status="ERROR", error_message=_capped_error(message),
    )


class NukeWorker:
    @staticmethod
    def run(infra_id: str) -> None:
        try:
            infra = Infrastructure.objects.get(id=infra_id)
        except Infrastructure.DoesNotExist:
            logger.error(f"Nuke: infrastructure {infra_id} not found; nothing to do")
            return

        run = NukeRun.objects.filter(infrastructure_id=infra_id).order_by('-created_at').first()
        if not run:
            logger.error(f"Nuke: no NukeRun row for {infra_id}; refusing to run untracked")
            return

        run.status = 'RUNNING'
        if not run.started_at:
            run.started_at = timezone.now()
        run.save(update_fields=['status', 'started_at', 'updated_at'])

        ctx = _NukeContext(infra=infra, run=run)
        for key, step_fn, resumable in ctx.STEPS:
            if key == "deployment_role" and run.leftovers:
                run.set_step(key, "skipped", {
                    "reason": "resources remain; access kept so a retry can remove them",
                })
                run.save(update_fields=["steps", "updated_at"])
                break
            if not NukeWorker._run_step(ctx, key, step_fn, resumable):
                return

        if run.leftovers:
            run.status = 'FAILED'
            run.finished_at = timezone.now()
            run.save(update_fields=['status', 'finished_at', 'updated_at'])
            _park_environment_error(infra_id, f"{len(run.leftovers)} resource(s) still present after nuke")
            NukeWorker._notify_failure(infra, f"{len(run.leftovers)} resource(s) still present after nuke")
            return

        NukeWorker._finalize_success(infra, run)

    @staticmethod
    def _run_step(ctx: "_NukeContext", key: str, step_fn, resumable: bool) -> bool:
        run = ctx.run
        existing = run.step(key)
        if resumable and existing and existing['status'] == 'success':
            return True

        run.set_step(key, 'running', None)
        run.save(update_fields=['steps', 'updated_at'])
        try:
            detail = step_fn(ctx)
        except PolicyRefreshRequiredForNuke as e:
            run.set_step(key, 'policy_refresh_required', str(e))
            run.status = 'FAILED'
            run.finished_at = timezone.now()
            run.save(update_fields=['steps', 'status', 'finished_at', 'updated_at'])
            _park_environment_error(str(ctx.infra.id), f"{key}: policy refresh required")
            NukeWorker._notify_failure(ctx.infra, f"{key}: policy refresh required")
            return False
        except Exception as e:
            logger.exception(f"Nuke step {key} failed for {ctx.infra.id}")
            run.set_step(key, 'failed', str(e))
            run.status = 'FAILED'
            run.finished_at = timezone.now()
            run.save(update_fields=['steps', 'status', 'finished_at', 'updated_at'])
            _park_environment_error(str(ctx.infra.id), f"{key}: {e}")
            NukeWorker._notify_failure(ctx.infra, f"{key}: {e}")
            return False

        run.set_step(key, 'success', detail)
        run.save(update_fields=['steps', 'leftovers', 'updated_at'])
        return True

    @staticmethod
    def _finalize_success(infra: Infrastructure, run: NukeRun) -> None:
        from api.services.platform_dns.teardown import has_live_dns_state

        infra_id = str(infra.id)
        if has_live_dns_state(infra_id):
            run.leftovers.append({
                "type": "platform_dns", "id": infra_id,
                "reason": "platform DNS records for this infrastructure are still live",
            })
            run.status = 'FAILED'
            run.finished_at = timezone.now()
            run.save(update_fields=['leftovers', 'status', 'finished_at', 'updated_at'])
            _park_environment_error(infra_id, "platform DNS records are still live")
            NukeWorker._notify_failure(infra, "platform DNS records are still live")
            return

        run.status = 'COMPLETED'
        run.finished_at = timezone.now()
        run.save(update_fields=['status', 'finished_at', 'updated_at'])

        user_id, name = infra.user_id, infra.name
        with transaction.atomic():
            Environment.objects.filter(infrastructure_id=infra_id).delete()
            infra.delete()

        try:
            from api.messaging.producer.producer import infra_producer
            infra_producer.publish_infrastructure_deleted(user_id=user_id, infra_id=infra_id)
        except Exception:
            logger.exception(f"Nuke: failed to publish infrastructure.deleted for {infra_id}")

        try:
            NotificationService.send_destroy_success(
                str(user_id), infra_id, name, manual_step_url=NukeWorker._manual_step_url(run),
            )
        except Exception:
            logger.exception(f"Nuke: failed to notify success for {infra_id}")
        audit_logger.info("nuke completed", extra={"infrastructure_id": infra_id, "user_id": str(user_id)})

    @staticmethod
    def _manual_step_url(run: NukeRun) -> str | None:
        step = run.step("deployment_role") or {}
        detail = step.get("detail") or {}
        if isinstance(detail, dict) and detail.get("action") == "customer_delete_required":
            return detail.get("console_url")
        return None

    @staticmethod
    def _notify_failure(infra: Infrastructure, error: str) -> None:
        try:
            NotificationService.send_destroy_failure(
                str(infra.user_id), str(infra.id), infra.name, _capped_error(error),
            )
        except Exception:
            logger.exception(f"Nuke: failed to notify failure for {infra.id}")
        audit_logger.error("nuke failed", extra={"infrastructure_id": str(infra.id), "error": error})
