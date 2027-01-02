from typing import ClassVar


class JobRunner:

    label = ""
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
        return None
