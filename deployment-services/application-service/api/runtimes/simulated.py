import hashlib
import logging
import re
import time
from typing import ClassVar

from django.db import transaction
from shared.errors.deploy_errors import sanitize_deploy_error

from api.common.naming import app_slug
from api.models.environment import Environment

logger = logging.getLogger(__name__)

STAGE_PAUSE_SECONDS = 1.5
ENVIRONMENT_WAIT_SECONDS = 30
BUILD_STAGES = ("BUILDING", "PUSHING_IMAGE", "DEPLOYING")


def _hash(value, length):
    return hashlib.sha256(str(value).encode()).hexdigest()[:length]


class SimulatedRuntime:
    label = None
    url_templates: ClassVar[dict] = {}
    service_templates: ClassVar[dict] = {}
    region_codes: ClassVar[dict] = {}

    def app_url(self, application, environment) -> str:
        infra = application.infrastructure
        template = self.url_templates[infra.compute_type]
        return template.format(
            slug=app_slug(application.name),
            hash=_hash(f"url:{application.id}", 10),
            endpoint=environment.alb_dns,
            region=infra.region or "",
            region_code=self.region_codes.get(infra.region, ""),
        )

    def service_ref(self, application, environment) -> str:
        infra = application.infrastructure
        return self.service_templates[infra.compute_type].format(
            slug=app_slug(application.name),
            cluster=environment.cluster_arn,
            scope=(environment.cluster_arn or "").split("/providers/")[0],
            project=infra.code,
            region=infra.region or "",
        )

    def _environment(self, application):
        deadline = time.monotonic() + ENVIRONMENT_WAIT_SECONDS
        while True:
            environment = Environment.objects.filter(infrastructure=application.infrastructure).first()
            if environment is not None and environment.status == "ACTIVE" and environment.alb_dns:
                return environment
            if time.monotonic() >= deadline:
                status = environment.status if environment else "MISSING"
                raise ValueError(f"Infrastructure environment is not ACTIVE (current status: {status})")
            time.sleep(1)

    @staticmethod
    def _resolved_sha(application):
        commit = application.project_commit_hash or ""
        if re.fullmatch(r"[0-9a-f]{40}", commit):
            return commit
        return _hash(f"{application.id}:{application.project_branch}", 40)

    @staticmethod
    def _set_status(application, value):
        application.status = value
        application.save(update_fields=["status"])
        time.sleep(STAGE_PAUSE_SECONDS)

    def deploy(self, service, application) -> str:
        from aws.platform_builder import MOCK_TASK_ID_PREFIX

        build_id = build_task_id = resolved_sha = image_digest = None
        try:
            environment = self._environment(application)
            build_id = f"sim-{_hash(f'{application.id}:{time.time_ns()}', 16)}"
            build_task_id = f"{MOCK_TASK_ID_PREFIX}{build_id}"
            resolved_sha = self._resolved_sha(application)
            image_digest = f"sha256:{_hash(f'{application.id}:{build_id}', 64)}"
            application.build_id, application.build_task_id = build_id, build_task_id
            application.save(update_fields=["build_id", "build_task_id"])
            for stage in BUILD_STAGES:
                self._set_status(application, stage)
            url = self.app_url(application, environment)
            with transaction.atomic():
                application.deployment_url = url
                application.service_arn = self.service_ref(application, environment)
                application.status = "ACTIVE"
                application.error_message = None
                application.save(update_fields=["deployment_url", "service_arn", "status", "error_message"])
                service._record_deployment(
                    application, image_tag=service._pinned_image_tag(application, resolved_sha),
                    resolved_sha=resolved_sha, status="SUCCEEDED", triggered_by="DEPLOY",
                    image_digest=image_digest, build_id=build_id, build_task_id=build_task_id,
                )
            logger.info(f"[demo] {self.label} application {application.name} deployed at {url}")
            return url
        except Exception as e:
            application.status = "FAILED"
            application.error_message = sanitize_deploy_error(e)
            application.save(update_fields=["status", "error_message"])
            if build_id:
                service._record_deployment(
                    application, image_tag=service._pinned_image_tag(application, resolved_sha),
                    resolved_sha=resolved_sha, status="FAILED", triggered_by="DEPLOY",
                    image_digest=image_digest, build_id=build_id, build_task_id=build_task_id,
                )
            raise

    def rollback(self, service, application, target) -> str:
        environment = self._environment(application)
        self._set_status(application, "DEPLOYING")
        url = self.app_url(application, environment)
        application.alloted_cpu, application.alloted_memory, application.port = target.cpu, target.memory, target.port
        application.deployment_url = url
        application.status = "ACTIVE"
        application.error_message = None
        application.save(update_fields=[
            "alloted_cpu", "alloted_memory", "port", "deployment_url", "status", "error_message",
        ])
        return url
