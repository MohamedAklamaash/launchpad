import uuid
from datetime import datetime, timezone

from api.types.infrastructure import InfrastructureResponse


def test_infrastructure_response_has_no_ceiling_fields():
    data = InfrastructureResponse(
        id=uuid.uuid4(), name="i", user_id=uuid.uuid4(), cloud_provider="aws",
        is_cloud_authenticated=True, metadata={}, created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc), invited_users=[],
    ).to_dict()
    assert "max_cpu" not in data and "max_memory" not in data


def test_ceiling_columns_are_dropped_from_the_model():
    from api.models.infrastructure import Infrastructure

    names = {f.name for f in Infrastructure._meta.get_fields()}
    assert "max_cpu" not in names and "max_memory" not in names
