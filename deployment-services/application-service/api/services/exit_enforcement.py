class InfrastructureExitedError(Exception):
    code = "infrastructure_exited"

    def __init__(self, message: str = "This infrastructure has exited and no longer accepts deploys or changes."):
        super().__init__(message)


def require_not_exited(infra) -> None:
    if infra is not None and getattr(infra, "exited_at", None) is not None:
        raise InfrastructureExitedError()
