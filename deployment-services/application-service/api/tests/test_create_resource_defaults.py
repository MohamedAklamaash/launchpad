"""ApplicationCreateSerializer declares alloted_cpu=0.25 and alloted_memory=0.5 defaults, so
a create that omits them must use those, not fail the shape check as zero. Found by the
Floci run in docs/LOCAL_AWS_EMULATOR.md."""
import uuid

import pytest
from shared.enums.orchestrator import ComputeType

from api.services.application_service import ApplicationService


@pytest.fixture
def owner(schema_db):
    from api.models.user import User
    return User.objects.create(id=uuid.uuid4(), email=f"a-{uuid.uuid4()}@e.io", user_name="a")


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr(
        "api.services.infrastructure_permissions.InfrastructurePermissions.can_create_application",
        staticmethod(lambda *_a, **_k: True),
    )
    monkeypatch.setattr("api.services.deployment_queue.DeploymentQueue.enqueue_deployment", lambda *a, **k: None)
    monkeypatch.setattr(
        "api.messaging.producer.producer.ApplicationEventProducer.publish_application_created",
        staticmethod(lambda *a, **k: None),
    )


def _infra(owner, compute_type):
    from api.models.infrastructure import Infrastructure
    return Infrastructure.objects.create(
        user=owner, name=f"i-{uuid.uuid4()}", cloud_provider="aws", code="123456789012",
        max_cpu=4.0, max_memory=8.0, compute_type=compute_type,
    )


@pytest.mark.parametrize("compute_type", [ComputeType.ECS_FARGATE, ComputeType.EKS])
def test_omitted_cpu_and_memory_use_serializer_defaults(quiet, owner, compute_type):
    infra = _infra(owner, compute_type)
    app = ApplicationService().create_application(owner, {
        "infrastructure_id": str(infra.id), "name": "web", "project_remote_url": "https://github.com/o/r",
    })
    app.refresh_from_db()
    assert (app.alloted_cpu, app.alloted_memory) == (0.25, 0.5)


def test_explicit_values_are_kept(quiet, owner):
    infra = _infra(owner, ComputeType.ECS_FARGATE)
    app = ApplicationService().create_application(owner, {
        "infrastructure_id": str(infra.id), "name": "web", "project_remote_url": "https://github.com/o/r",
        "alloted_cpu": 1.0, "alloted_memory": 2.0,
    })
    app.refresh_from_db()
    assert (app.alloted_cpu, app.alloted_memory) == (1.0, 2.0)
