from typing import ClassVar


class JobRunner:
    """One compute target's way of running a worker (a long-running process, restarted if it dies) or a
    cron job (a process started on a schedule). Registered per compute in api/jobs/registry.py."""

    label = ""
    # What the target itself enforces for a cron job; the UI says "not enforced" for a False.
    enforces: ClassVar[dict] = {"timeout": False, "retries": False}
    records_history = False

    def deploy(self, service, application, image) -> None:
        raise NotImplementedError

    def sleep(self, application) -> None:
        raise NotImplementedError

    def wake(self, application) -> None:
        raise NotImplementedError

    def runs(self, application, limit) -> list:
        return []

    def worker_running(self, application) -> bool | None:
        """Whether a worker has a live process; None when the target cannot say cheaply."""
        return None
