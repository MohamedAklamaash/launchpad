"""Sleep, wake and run history for worker and cron apps, through the runner of their compute."""
import logging

from api.jobs.registry import resolve_runner

logger = logging.getLogger(__name__)

HISTORY_LIMIT_MAX = 50
NO_HISTORY_NOTE = "Run history is not recorded on this target: see logs"
HISTORY_UNREADABLE_NOTE = "Run history could not be read right now: see logs"


def _runner(application):
    runner = resolve_runner(application)
    if runner is None:
        raise ValueError("Background workers and cron jobs are not available on this target yet")
    return runner


def sleep_background(application) -> None:
    replicas = _runner(application).sleep(application)
    application.is_sleeping = True
    application.status = "SLEEPING"
    fields = ["is_sleeping", "status"]
    if replicas:
        application.desired_count = replicas
        fields.append("desired_count")
    application.save(update_fields=fields)
    logger.info("%s application %s put to sleep", application.kind, application.name)


def wake_background(application) -> None:
    runner = _runner(application)
    if getattr(runner, "async_wake", False):
        from api.services.deployment_queue import DeploymentQueue

        application.is_sleeping = False
        application.status = "DEPLOYING"
        application.save(update_fields=["is_sleeping", "status"])
        DeploymentQueue.enqueue_wake(application.id, application.infrastructure_id)
        return
    runner.wake(application)
    _mark_awake(application)


def complete_wake_background(application) -> None:
    _runner(application).wake(application)
    _mark_awake(application)


def _mark_awake(application) -> None:
    application.is_sleeping = False
    application.status = "ACTIVE"
    application.error_message = None
    application.save(update_fields=["is_sleeping", "status", "error_message"])


def run_history(application, limit) -> dict:
    runner = resolve_runner(application)
    if runner is None or not runner.records_history:
        return {"supported": False, "runs": [], "note": NO_HISTORY_NOTE}
    try:
        runs = runner.runs(application, max(1, min(int(limit), HISTORY_LIMIT_MAX)))
    except Exception:
        logger.exception("Could not read run history for application %s", application.id)
        return {"supported": True, "runs": [], "note": HISTORY_UNREADABLE_NOTE}
    return {"supported": True, "runs": [r.as_dict() for r in runs], "note": None}
