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


def test_ceiling_columns_default_to_zero_so_inserts_need_no_value():
    from api.models.infrastructure import Infrastructure

    assert Infrastructure._meta.get_field("max_cpu").default == 0
    assert Infrastructure._meta.get_field("max_memory").default == 0
