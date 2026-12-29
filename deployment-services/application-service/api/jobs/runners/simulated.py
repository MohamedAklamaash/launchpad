from datetime import datetime, timezone
from typing import ClassVar

from api.jobs import cron
from api.jobs.runners.base import JobRunner
from api.jobs.types import SUCCEEDED, JobRun
from shared.cloud_catalog import CRON

DEMO_RUNS = 3


class SimulatedJobRunner(JobRunner):
    """Demo deployments have no cloud behind them: a deploy only records state, and a cron app reports the
    last few scheduled times as runs that succeeded."""

    label = "Demo"
    enforces: ClassVar[dict] = {"timeout": True, "retries": True}
    records_history = True

    def deploy(self, service, application, image) -> None:
        application.job_state = {**(application.job_state or {}), "simulated": True}
        application.save(update_fields=["job_state"])

    def sleep(self, application) -> int | None:
        return None

    def wake(self, application) -> None:
        return None

    def runs(self, application, limit) -> list:
        if application.kind != CRON or application.is_sleeping or not application.job_config:
            return []
        config = application.job_config
        fire_times = cron.previous_runs(config["schedule"], config.get("timezone") or "UTC", min(limit, DEMO_RUNS))
        return [JobRun(t, t.replace(second=3), 0, SUCCEEDED) for t in fire_times if t < datetime.now(timezone.utc)]

    def worker_running(self, application) -> bool | None:
        return None if application.is_sleeping else True
