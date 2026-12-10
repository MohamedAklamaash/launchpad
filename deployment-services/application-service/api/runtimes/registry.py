from shared.cloud_catalog import PROVIDER_IDS
from shared.mode import is_dev_mode

from api.runtimes.azure import AzureDemoRuntime
from api.runtimes.gcp import GcpDemoRuntime

# None means the provider's deploy, rollback, logs and metrics run on the existing
# application-service code (ECS/EKS); anything else is a runtime chosen here.
PROVIDER_RUNTIMES = {"aws": None, "gcp": GcpDemoRuntime(), "azure": AzureDemoRuntime()}


class PreviewRuntimeUnavailable(ValueError):
    pass


def select_runtime(application):
    from api.common.envs.application import app_config

    infra = application.infrastructure
    runtime = PROVIDER_RUNTIMES.get(str(infra.cloud_provider or "").lower())
    if runtime is None:
        return None
    if not (infra.is_mock and is_dev_mode(app_config.mode)):
        raise PreviewRuntimeUnavailable(
            f"{runtime.label} is in Preview: deployments run only on demo deployments for now."
        )
    return runtime


def select_runtime_or_fail(application):
    try:
        return select_runtime(application)
    except PreviewRuntimeUnavailable as e:
        application.status = "FAILED"
        application.error_message = str(e)
        application.save(update_fields=["status", "error_message"])
        raise


def missing_runtimes():
    return sorted(set(PROVIDER_IDS) - set(PROVIDER_RUNTIMES))
