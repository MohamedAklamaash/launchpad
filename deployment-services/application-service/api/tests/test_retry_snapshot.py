"""Retry and delete must snapshot runtime_refs the way they snapshot ARNs, or the k8s
objects of the previous attempt are orphaned the moment the column is nulled."""
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from shared.enums.orchestrator import ComputeType

REFS = {
    "runtime": "eks", "namespace": "app-myapp", "configmap": "myapp-nginx",
    "deployment": "myapp", "service": "myapp", "ingress": "myapp",
}


@pytest.fixture
def application(schema_db):
    from api.models.application import Application
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.com", user_name="t")
    infra = Infrastructure.objects.create(
        user=user, name="infra-x", cloud_provider="aws", compute_type="eks",
        max_cpu=4.0, max_memory=8.0, code="000000000000",
    )
    return Application.objects.create(
        user=user, infrastructure=infra, name="myapp",
        project_remote_url="https://github.com/o/r", project_branch="main",
        project_commit_hash="", status="FAILED", runtime_refs=REFS,
    )


@pytest.fixture
def enqueued(monkeypatch):
    from api.services.deployment_queue import DeploymentQueue

    cleanup = MagicMock()
    monkeypatch.setattr(DeploymentQueue, "enqueue_cleanup", staticmethod(cleanup))
    monkeypatch.setattr(DeploymentQueue, "enqueue_deployment", staticmethod(MagicMock()))
    return cleanup


@pytest.mark.django_db
def test_retry_snapshots_and_nulls_runtime_refs(application, enqueued, monkeypatch):
    from api.views.application import ApplicationRetryDeployView

    monkeypatch.setattr(
        "api.services.infrastructure_permissions.InfrastructurePermissions.can_update_application",
        staticmethod(lambda *_a: True),
    )
    request = SimpleNamespace(user=SimpleNamespace(id=application.user_id))

    response = ApplicationRetryDeployView().post(request, pk=str(application.id))

    assert response.status_code == 202
    application.refresh_from_db()
    assert application.runtime_refs is None
    assert enqueued.call_args.kwargs["runtime"] == "eks"
    assert enqueued.call_args.kwargs["refs"] == REFS


@pytest.mark.django_db
def test_delete_snapshots_runtime_refs_into_the_cleanup_job(application, enqueued, monkeypatch):
    from api.services.application_service import ApplicationService

    monkeypatch.setattr(
        "api.services.infrastructure_permissions.InfrastructurePermissions.can_delete_application",
        staticmethod(lambda *_a: True),
    )
    monkeypatch.setattr("api.services.application_service.DeploymentLock", MagicMock())
    monkeypatch.setattr(
        "api.services.application_service.ApplicationEventProducer.publish_application_deleted",
        staticmethod(MagicMock()),
    )

    ApplicationService().delete_application(str(application.user_id), str(application.id))

    assert enqueued.call_args.kwargs["runtime"] == "eks"
    assert enqueued.call_args.kwargs["refs"] == REFS


@pytest.mark.django_db
def test_ecs_application_still_enqueues_the_legacy_shape(application, enqueued, monkeypatch):
    from api.services.application_service import ApplicationService

    application.runtime_refs = None
    application.target_group_arn = "arn:aws:elasticloadbalancing:::targetgroup/t/1"
    application.save()
    # The shared fixture builds an EKS infrastructure. Clearing runtime_refs alone would
    # leave compute_type as "eks", so an ECS-path regression could pass unnoticed here.
    application.infrastructure.compute_type = ComputeType.ECS_FARGATE
    application.infrastructure.save(update_fields=["compute_type"])
    monkeypatch.setattr(
        "api.services.infrastructure_permissions.InfrastructurePermissions.can_delete_application",
        staticmethod(lambda *_a: True),
    )
    monkeypatch.setattr("api.services.application_service.DeploymentLock", MagicMock())
    monkeypatch.setattr(
        "api.services.application_service.ApplicationEventProducer.publish_application_deleted",
        staticmethod(MagicMock()),
    )

    ApplicationService().delete_application(str(application.user_id), str(application.id))

    assert enqueued.call_args.kwargs["runtime"] is None
    assert enqueued.call_args.kwargs["target_group_arn"].endswith("targetgroup/t/1")


# ── a retry must never schedule the deletion of a service that has served a successful deployment ──

@pytest.fixture
def live_application(application):
    from api.models.deployment import Deployment

    application.service_arn = "arn:aws:ecs:us-east-2:000000000000:service/c/myapp-service"
    application.target_group_arn = "arn:aws:elasticloadbalancing:us-east-2:000000000000:targetgroup/myapp/1"
    application.listener_rule_arn = "arn:aws:elasticloadbalancing:us-east-2:000000000000:listener-rule/app/x/1/2/3"
    application.task_definition_arn = "arn:aws:ecs:us-east-2:000000000000:task-definition/myapp:7"
    application.save()
    Deployment.objects.create(
        application=application, image_tag="myapp-abc", tag_source="commit", compute_type="ecs_fargate",
        env_keys=[], env_values_hash="0" * 64, cpu=0.25, memory=0.5, port=8080, status=Deployment.STATUS_SUCCEEDED,
    )
    return application


@pytest.mark.django_db
def test_retry_of_a_previously_live_app_keeps_its_resources_and_schedules_no_cleanup(live_application, enqueued, monkeypatch):
    """Real run (lp-real-e2e): a deploy failed at source fetch, Retry queued a cleanup carrying the LIVE
    service's ARN, and once the retried deploy had succeeded the cleanup deleted that service."""
    from api.services.deployment_queue import DeploymentQueue
    from api.views.application import ApplicationRetryDeployView

    monkeypatch.setattr(
        "api.services.infrastructure_permissions.InfrastructurePermissions.can_update_application",
        staticmethod(lambda *_a: True),
    )
    request = SimpleNamespace(user=SimpleNamespace(id=live_application.user_id))

    response = ApplicationRetryDeployView().post(request, pk=str(live_application.id))

    assert response.status_code == 202
    live_application.refresh_from_db()
    assert live_application.status == "CREATED"
    assert live_application.service_arn and live_application.target_group_arn and live_application.task_definition_arn
    enqueued.assert_not_called()
    DeploymentQueue.enqueue_deployment.assert_called_once()


@pytest.mark.django_db
def test_cleanup_job_skips_resources_a_newer_deployment_owns(live_application):
    """The worker re-reads the application before deleting: an ARN the row holds again is live."""
    from api.management.commands.run_worker import live_refs, without_live_refs

    job = {
        "app_id": str(live_application.id), "action": "cleanup",
        "infrastructure_id": str(live_application.infrastructure_id),
        "service_arn": live_application.service_arn,                 # live again: must be kept
        "listener_rule_arn": "arn:aws:elasticloadbalancing:us-east-2:000000000000:listener-rule/app/x/1/2/OLD",
        "target_group_arn": live_application.target_group_arn,       # live: kept
        "task_definition_arn": "arn:aws:ecs:us-east-2:000000000000:task-definition/myapp:6",  # old: removed
        "retry_count": 0,
    }
    live = live_refs(live_application.id)
    assert live_application.service_arn in live and live_application.target_group_arn in live

    cleaned = without_live_refs(job, live)

    assert cleaned["service_arn"] is None and cleaned["target_group_arn"] is None
    assert cleaned["listener_rule_arn"] == job["listener_rule_arn"]
    assert cleaned["task_definition_arn"] == job["task_definition_arn"]
    assert cleaned["app_id"] == job["app_id"] and cleaned["retry_count"] == 0


@pytest.mark.django_db
def test_live_refs_of_a_deleted_application_row_are_empty():
    from api.management.commands.run_worker import live_refs

    assert live_refs(uuid.uuid4()) == set()
