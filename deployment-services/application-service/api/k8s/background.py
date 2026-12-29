"""Workers and cron jobs on Kubernetes: a Deployment with no Service or Ingress, or a CronJob, in the
same namespace, labels and container name the web deployer uses so logs, metrics and delete find them.

The BYO ServiceAccount may create, get, list and delete CronJobs but not patch them (byo/policy.json), so
a CronJob is never updated in place: it is deleted and created again, and a sleeping cron app is a deleted
CronJob that wake applies again."""
import logging

from kubernetes import client as k8s
from kubernetes.client.rest import ApiException

from api.jobs.types import FAILED, RUNNING, SUCCEEDED, UNKNOWN, JobRun
from api.k8s.deployer import K8sDeployer, delete_object, runtime_refs_for

logger = logging.getLogger(__name__)

JOB_HISTORY_LIMIT = 5
UTC_NAMES = ("", "UTC", "Etc/UTC")


def _job_run(job) -> JobRun:
    status = job.status
    started = status.start_time if status else None
    finished = status.completion_time if status else None
    conditions = {c.type: c.status for c in (status.conditions or [])} if status else {}
    if status and status.succeeded:
        return JobRun(started, finished, 0, SUCCEEDED)
    if conditions.get("Failed") == "True":
        failed_at = next((c.last_transition_time for c in status.conditions if c.type == "Failed"), None)
        return JobRun(started, failed_at, None, FAILED)
    return JobRun(started, None, None, RUNNING if started else UNKNOWN)


class K8sBackgroundDeployer(K8sDeployer):
    def _background_env(self) -> list:
        return [k8s.V1EnvVar(name=k, value=str(v)) for k, v in (self.application.envs or {}).items()]

    def _args(self) -> list | None:
        import shlex

        return shlex.split(self.application.start_command or "") or None

    def _container(self, image_uri) -> k8s.V1Container:
        resources = self._app_resources()
        return k8s.V1Container(
            name=f"{self.slug}-app", image=image_uri, args=self._args(), env=self._background_env(),
            resources=k8s.V1ResourceRequirements(requests=resources, limits=resources),
            security_context=self._security_context(),
        )

    def _pod_spec(self, image_uri, restart_policy) -> k8s.V1PodSpec:
        return k8s.V1PodSpec(
            automount_service_account_token=False, restart_policy=restart_policy,
            image_pull_secrets=[k8s.V1LocalObjectReference(name=n) for n in self.target.image_pull_secrets] or None,
            containers=[self._container(image_uri)],
        )

    def _pod_labels(self) -> dict:
        return {"app": self.slug}

    def worker_manifest(self, image_uri) -> k8s.V1Deployment:
        return k8s.V1Deployment(
            metadata=k8s.V1ObjectMeta(name=self.slug, labels=self._pod_labels()),
            spec=k8s.V1DeploymentSpec(
                replicas=self._replicas(),
                selector=k8s.V1LabelSelector(match_labels=self._pod_labels()),
                template=k8s.V1PodTemplateSpec(
                    metadata=k8s.V1ObjectMeta(labels=self._pod_labels()),
                    spec=self._pod_spec(image_uri, "Always"),
                ),
            ),
        )

    def cronjob_manifest(self, image_uri) -> k8s.V1CronJob:
        config = self.application.job_config
        zone = config.get("timezone") or ""
        return k8s.V1CronJob(
            metadata=k8s.V1ObjectMeta(name=self.slug, labels=self._pod_labels()),
            spec=k8s.V1CronJobSpec(
                schedule=config["schedule"],
                time_zone=None if zone in UTC_NAMES else zone,
                concurrency_policy=config.get("concurrency_policy", "forbid").capitalize(),
                successful_jobs_history_limit=JOB_HISTORY_LIMIT,
                failed_jobs_history_limit=JOB_HISTORY_LIMIT,
                job_template=k8s.V1JobTemplateSpec(
                    metadata=k8s.V1ObjectMeta(labels=self._pod_labels()),
                    spec=k8s.V1JobSpec(
                        backoff_limit=int(config.get("retries", 0)),
                        active_deadline_seconds=int(config.get("timeout_seconds", 3600)),
                        template=k8s.V1PodTemplateSpec(
                            metadata=k8s.V1ObjectMeta(labels=self._pod_labels()),
                            spec=self._pod_spec(image_uri, "Never"),
                        ),
                    ),
                ),
            ),
        )

    def _record_refs(self, **extra) -> dict:
        refs = runtime_refs_for(
            self.slug, self.target.runtime_ref, namespace=self.namespace, owns_namespace=self.target.owns_namespace,
        )
        refs.update(extra)
        self.application.runtime_refs = refs
        self.application.save(update_fields=["runtime_refs"])
        return refs

    def deploy_worker(self, image_uri, created_resources) -> dict:
        refs = self._record_refs()
        with self._apis() as apis:
            self._record(created_resources, "namespace", self._ensure_namespace(apis))
            manifest = self.worker_manifest(image_uri)
            created = self._create(
                lambda: apis.apps.create_namespaced_deployment(self.namespace, manifest), "Deployment", self.slug,
            )
            if not created:
                apis.apps.patch_namespaced_deployment(self.slug, self.namespace, manifest)
            self._record(created_resources, "deployment", created)
            self._wait_for_rollout(apis)
        return refs

    def apply_cronjob(self, apis, image_uri) -> None:
        manifest = self.cronjob_manifest(image_uri)
        try:
            apis.batch.read_namespaced_cron_job(self.slug, self.namespace)
            self.remove_cronjob(apis)
        except ApiException as e:
            if e.status != 404:
                raise
        apis.batch.create_namespaced_cron_job(self.namespace, manifest)
        logger.info(f"Applied CronJob {self.slug} in {self.namespace}")

    def remove_cronjob(self, apis) -> None:
        delete_object(apis, {"kind": "cronjob", "namespace": self.namespace, "name": self.slug})

    def deploy_cron(self, image_uri, created_resources) -> dict:
        refs = self._record_refs(cronjob=self.slug)
        with self._apis() as apis:
            self._record(created_resources, "namespace", self._ensure_namespace(apis))
            self.apply_cronjob(apis, image_uri)
        return refs

    def scale_worker(self, replicas) -> int:
        with self._apis() as apis:
            current = apis.apps.read_namespaced_deployment(self.slug, self.namespace)
            previous = (current.spec.replicas if current and current.spec else None) or 1
            apis.apps.patch_namespaced_deployment(self.slug, self.namespace, {"spec": {"replicas": replicas}})
        return previous

    def pause_cron(self) -> None:
        with self._apis() as apis:
            self.remove_cronjob(apis)

    def resume_cron(self, image_uri) -> None:
        with self._apis() as apis:
            self.apply_cronjob(apis, image_uri)

    def runs(self, limit) -> list:
        with self._apis() as apis:
            jobs = apis.batch.list_namespaced_job(self.namespace, label_selector=f"app={self.slug}").items
        runs = [_job_run(j) for j in jobs]
        runs.sort(key=lambda r: r.started_at.timestamp() if r.started_at else 0, reverse=True)
        return runs[:limit]

    def worker_running(self) -> bool:
        with self._apis() as apis:
            deployment = apis.apps.read_namespaced_deployment(self.slug, self.namespace)
        return bool(deployment.status and (deployment.status.available_replicas or 0) > 0)

