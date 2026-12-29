"""Deploy and roll back a worker or cron app. Mirrors a runtime's deploy/rollback contract
(api/runtimes/registry.py) so ApplicationDeploymentService can hand a non-web app straight to it."""
import logging

from api.jobs.config import JobConfigError, jobs_enabled
from api.jobs.registry import job_runner_for
from api.jobs.types import BuiltImage

logger = logging.getLogger(__name__)


def build_image(service, application) -> BuiltImage:
    service._enforce_build_budgets(application)
    concurrency_key = service._build_concurrency_key(application)
    try:
        handle = service._start_platform_build(application)
        result = service._wait_for_platform_build(application, handle)
    finally:
        service._release_build_concurrency_slot(concurrency_key)
    return BuiltImage(
        tag=service._pinned_image_tag(application, result.resolved_sha), resolved_sha=result.resolved_sha,
        digest=result.image_digest, build_id=handle.build_id, build_task_id=application.build_task_id,
        destination=handle.destination,
    )


def _runner_or_fail(application, runtime):
    if not jobs_enabled():
        raise JobConfigError("Background workers and cron jobs are not enabled on this deployment")
    runner = job_runner_for(application, runtime)
    if runner is None:
        raise JobConfigError("Background workers and cron jobs are not available on this target yet")
    return runner


def _activate(application) -> None:
    application.deployment_url = None
    application.status = "ACTIVE"
    application.error_message = None
    application.is_sleeping = False
    application.save(update_fields=["deployment_url", "status", "error_message", "is_sleeping"])


class BackgroundJobDeployer:
    def deploy(self, service, application):
        from api.runtimes.registry import select_runtime_or_fail
        from api.services.application_deployment_service import mark_deploy_failed

        runtime = select_runtime_or_fail(application)
        image = None
        try:
            runner = _runner_or_fail(application, runtime)
            image = build_image(service, application)
            application.status = "DEPLOYING"
            application.save(update_fields=["status"])
            service._abort_if_exited(application)
            runner.deploy(service, application, image)
            _activate(application)
            self._record(service, application, image, "SUCCEEDED")
            logger.info("Application %s (%s) deployed", application.name, application.kind)
        except Exception as e:
            logger.exception("Deployment failed for %s application %s", application.kind, application.name)
            mark_deploy_failed(application, e)
            if image is not None:
                self._record(service, application, image, "FAILED")
            raise

    def rollback(self, service, application, target):
        from api.runtimes.registry import select_runtime_or_fail

        runtime = select_runtime_or_fail(application)
        runner = _runner_or_fail(application, runtime)
        image = BuiltImage(tag=target.image_tag, resolved_sha=target.commit_sha, digest=target.image_digest)
        original = (application.alloted_cpu, application.alloted_memory)
        application.alloted_cpu, application.alloted_memory = target.cpu, target.memory
        try:
            application.status = "DEPLOYING"
            application.save(update_fields=["status", "alloted_cpu", "alloted_memory"])
            service._abort_if_exited(application)
            runner.deploy(service, application, image)
        except Exception:
            application.alloted_cpu, application.alloted_memory = original
            raise
        _activate(application)

    @staticmethod
    def _record(service, application, image, status) -> None:
        service._record_deployment(
            application, image_tag=image.tag, resolved_sha=image.resolved_sha, status=status,
            triggered_by="DEPLOY", image_digest=image.digest, build_id=image.build_id,
            build_task_id=image.build_task_id,
        )


background_jobs = BackgroundJobDeployer()
