from api.jobs.runners.base import JobRunner
from api.jobs.runners.ec2 import Ec2JobRunner
from api.jobs.runners.ecs import EcsJobRunner
from api.jobs.runners.kubernetes import K8sJobRunner
from api.jobs.runners.simulated import SimulatedJobRunner
from api.runtimes.simulated import SimulatedRuntime

_KUBERNETES = K8sJobRunner()

JOB_RUNNERS: dict[str, JobRunner] = {
    "ecs_fargate": EcsJobRunner(),
    "eks": _KUBERNETES,
    "byo_k8s": _KUBERNETES,
    "ec2": Ec2JobRunner(),
}
SIMULATED = SimulatedJobRunner()


def job_runner_for(application, runtime=None) -> JobRunner | None:
    if isinstance(runtime, SimulatedRuntime):
        return SIMULATED if application.infrastructure.compute_type in JOB_RUNNERS else None
    return JOB_RUNNERS.get(application.infrastructure.compute_type)


def resolve_runner(application) -> JobRunner | None:
    from api.runtimes.registry import PreviewRuntimeUnavailable, select_runtime

    try:
        runtime = select_runtime(application)
    except PreviewRuntimeUnavailable:
        return None
    return job_runner_for(application, runtime)
