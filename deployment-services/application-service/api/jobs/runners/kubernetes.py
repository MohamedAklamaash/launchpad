"""Kubernetes (EKS and a cluster the customer brings): the cloud-neutral deployer in api/k8s/ does the work."""
from typing import ClassVar

from api.jobs.runners.base import JobRunner
from api.k8s.background import K8sBackgroundDeployer
from api.k8s.targets import platform_session
from api.runtimes.kubernetes import _active_environment, _environment, _image
from shared.cloud_catalog import CRON


def _deployer(application, environment) -> K8sBackgroundDeployer:
    session = platform_session(application.infrastructure)
    return K8sBackgroundDeployer(session, application, environment)


class K8sJobRunner(JobRunner):
    label = "Kubernetes"
    enforces: ClassVar[dict] = {"timeout": True, "retries": True}
    records_history = True

    def deploy(self, service, application, image) -> None:
        environment = _environment(application)
        deployer = _deployer(application, environment)
        image_uri = _image(environment, application, image.tag, image.digest)
        created = []
        try:
            if application.kind == CRON:
                deployer.deploy_cron(image_uri, created)
            else:
                deployer.deploy_worker(image_uri, created)
        except Exception:
            self._unwind(deployer, created)
            raise
        application.job_state = {**(application.job_state or {}), "image": image_uri}
        application.save(update_fields=["job_state"])

    @staticmethod
    def _unwind(deployer, created) -> None:
        import logging

        for _, ref in reversed(created):
            try:
                deployer.delete_object(ref)
            except Exception as cleanup_error:
                logging.getLogger(__name__).error(
                    f"Failed to clean up {ref.get('kind')} {ref.get('name')}: {cleanup_error}"
                )

    def sleep(self, application) -> int | None:
        deployer = _deployer(application, _active_environment(application))
        if application.kind == CRON:
            deployer.pause_cron()
            return None
        return deployer.scale_worker(0)

    def wake(self, application) -> None:
        deployer = _deployer(application, _active_environment(application))
        if application.kind == CRON:
            deployer.resume_cron((application.job_state or {}).get("image"))
            return
        deployer.scale_worker(application.desired_count if application.desired_count > 0 else 1)

    def runs(self, application, limit) -> list:
        return _deployer(application, _active_environment(application)).runs(limit)

    def worker_running(self, application) -> bool | None:
        if application.kind == CRON:
            return None
        return _deployer(application, _active_environment(application)).worker_running()
