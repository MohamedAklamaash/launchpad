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


def test_managed_compute_needs_no_size_and_uses_catalog_default(quiet, owner):
    from shared.cloud_catalog import MANAGED_DEFAULT_CPU, MANAGED_DEFAULT_MEMORY
    infra = _infra(owner, ComputeType.ECS_FARGATE)
    app = ApplicationService().create_application(owner, {
        "infrastructure_id": str(infra.id), "name": "web", "project_remote_url": "https://github.com/o/r",
    })
    assert (app.alloted_cpu, app.alloted_memory) == (MANAGED_DEFAULT_CPU, MANAGED_DEFAULT_MEMORY)
    assert app.machine_size == ""


def test_managed_compute_drops_a_stray_machine_size(quiet, owner):
    infra = _infra(owner, ComputeType.EKS)
    app = ApplicationService().create_application(owner, {
        "infrastructure_id": str(infra.id), "name": "web", "project_remote_url": "https://github.com/o/r",
        "machine_size": "t3.large",
    })
    assert app.machine_size == ""


def test_vm_compute_takes_its_size_from_the_machine_type(quiet, owner):
    infra = _infra(owner, ComputeType.EC2)
    infra.max_cpu, infra.max_memory = 16.0, 64.0
    infra.save()
    app = ApplicationService().create_application(owner, {
        "infrastructure_id": str(infra.id), "name": "web", "project_remote_url": "https://github.com/o/r",
        "machine_size": "t3.large", "alloted_cpu": 0.25, "alloted_memory": 0.5,
    })
    app.refresh_from_db()
    assert (app.machine_size, app.alloted_cpu, app.alloted_memory) == ("t3.large", 2.0, 8.0)


def test_vm_compute_defaults_to_the_smallest_machine_type(quiet, owner):
    infra = _infra(owner, ComputeType.EC2)
    app = ApplicationService().create_application(owner, {
        "infrastructure_id": str(infra.id), "name": "web", "project_remote_url": "https://github.com/o/r",
    })
    assert (app.machine_size, app.alloted_cpu, app.alloted_memory) == ("t3.small", 2.0, 2.0)


def test_vm_compute_rejects_a_machine_type_from_another_cloud(quiet, owner):
    infra = _infra(owner, ComputeType.EC2)
    with pytest.raises(ValueError, match="Unknown machine size"):
        ApplicationService().create_application(owner, {
            "infrastructure_id": str(infra.id), "name": "web", "project_remote_url": "https://github.com/o/r",
            "machine_size": "e2-medium",
        })


def test_vm_resize_follows_the_catalog_and_ignores_raw_cpu(quiet, owner):
    infra = _infra(owner, ComputeType.EC2)
    svc = ApplicationService()
    app = svc.create_application(owner, {
        "infrastructure_id": str(infra.id), "name": "web", "project_remote_url": "https://github.com/o/r",
    })
    updated = svc.update_application(owner.id, str(app.id), {"machine_size": "t3.medium", "alloted_cpu": 99}, actor=owner)
    assert (updated.machine_size, updated.alloted_cpu, updated.alloted_memory) == ("t3.medium", 2.0, 4.0)
