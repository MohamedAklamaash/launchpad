from django.conf import settings
from shared.cloud_catalog import (
    BETA,
    CONTAINERS,
    GA,
    KUBERNETES,
    PROVIDER_IDS,
    VM,
    compute_kind,
    status_of,
)
from shared.mode import is_dev_mode

from api.runtimes.azure import AzureDemoRuntime
from api.runtimes.byo import ByoKubernetesDemoRuntime
from api.runtimes.ec2 import Ec2DockerRuntime
from api.runtimes.gcp import GcpDemoRuntime
from api.runtimes.kubernetes import BrokeredKubernetesRuntime
from api.runtimes.serverless import ServerlessRuntime
from api.runtimes.vm import VmDemoRuntime

# None means the provider's deploy, rollback, logs and metrics run on the existing
# application-service code (ECS/EKS); anything else is a runtime chosen here.
PROVIDER_RUNTIMES = {
    "aws": None, "gcp": GcpDemoRuntime(), "azure": AzureDemoRuntime(), "byo": ByoKubernetesDemoRuntime(),
}
# A compute kind that runs the same way on every provider takes precedence over the provider.
KIND_RUNTIMES = {VM: VmDemoRuntime()}

# Real (non-demo) Beta runtimes, by (compute kind, provider). Selected only for a real
# infrastructure whose provider is listed in REAL_PROVISIONING_PROVIDERS; everything else that
# has a demo runtime is refused with PreviewRuntimeUnavailable. AWS ECS/EKS never get here; AWS is GA, so
# its entry sets needs_provider_opt_in = False (the VM_ENABLED gate on creating the infrastructure applies).
REAL_RUNTIMES = {
    (VM, "aws"): Ec2DockerRuntime(),
    (CONTAINERS, "gcp"): ServerlessRuntime("Google Cloud"),
    (CONTAINERS, "azure"): ServerlessRuntime("Azure"),
    (KUBERNETES, "byo"): BrokeredKubernetesRuntime(),
    (KUBERNETES, "gcp"): BrokeredKubernetesRuntime(),
    (KUBERNETES, "azure"): BrokeredKubernetesRuntime(),
}


def real_runtime_for(infra):
    provider = str(infra.cloud_provider or "").lower()
    if getattr(infra, "is_mock", False):
        return None
    runtime = REAL_RUNTIMES.get((compute_kind(infra.compute_type), provider))
    if runtime is not None and provider not in settings.REAL_PROVISIONING_PROVIDERS \
            and getattr(runtime, "needs_provider_opt_in", True):
        return None
    return runtime


def runtime_by_ref(runtime_ref):
    """The real runtime that records `runtime_ref` in an application's runtime_refs, if any."""
    if not runtime_ref:
        return None
    return next((r for r in REAL_RUNTIMES.values() if getattr(r, "runtime_ref", None) == runtime_ref), None)


def runtime_for(infra):
    kind_runtime = KIND_RUNTIMES.get(compute_kind(infra.compute_type))
    if kind_runtime is not None:
        return kind_runtime
    return PROVIDER_RUNTIMES.get(str(infra.cloud_provider or "").lower())


class PreviewRuntimeUnavailable(ValueError):
    pass


def select_runtime(application):
    from api.common.envs.application import app_config

    infra = application.infrastructure
    runtime = runtime_for(infra)
    if runtime is None:
        return None
    if infra.is_mock and is_dev_mode(app_config.mode):
        return runtime
    real = real_runtime_for(infra)
    if real is not None and not is_dev_mode(app_config.mode):
        return real
    raise PreviewRuntimeUnavailable(unavailable_message(runtime, infra))


def unavailable_message(runtime, infra):
    status = status_of(infra.compute_type)
    if status == GA:
        return f"{runtime.label}: real deployments are not enabled on this deployment (the operator has not turned them on)."
    if status == BETA:
        return (
            f"{runtime.label} is in Beta (live and real-capable, not yet verified on a real account): "
            "real deployments are not enabled on this deployment."
        )
    return f"{runtime.label} is in Preview: deployments run only on demo deployments for now."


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


def simulated_deploy_lines(application, build_id) -> list:
    runtime = runtime_for(application.infrastructure)
    lines_for = getattr(runtime, "deploy_lines", None)
    return lines_for(application, build_id) if lines_for else []
