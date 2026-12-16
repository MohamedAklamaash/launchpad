from typing import Any

from api.cloud_providers.registry import adapter_for
from api.models.infrastructure import Infrastructure
from api.types.infrastructure import InfrastructureResponse
from django.conf import settings
from shared.cloud_catalog import GA


class InfrastructureSerializer:
    @staticmethod
    def serialize_instance(instance: Infrastructure) -> dict[str, Any]:
        adapter = adapter_for(instance.cloud_provider)
        platform_account_id, platform_user = adapter.platform_principal() if adapter else (None, None)
        invited_users_details = [] if settings.ORGS_ENABLED else [
            {
                'id': str(u.id),
                'email': u.email,
                'user_name': u.user_name,
                'role': u.role,
            }
            for u in instance.invited_users.all()
        ]
        try:
            env = instance.environments.latest('created_at')
            status = env.status
        except Exception:
            status = "UNKNOWN"

        response = InfrastructureResponse(
            id=instance.id,
            name=instance.name,
            user_id=instance.user_id,
            cloud_provider=instance.cloud_provider,
            compute_type=instance.compute_type,
            max_cpu=instance.max_cpu,
            max_memory=instance.max_memory,
            is_cloud_authenticated=instance.is_cloud_authenticated,
            code=instance.code,
            metadata=instance.metadata,
            created_at=instance.created_at,
            updated_at=instance.updated_at,
            invited_users=invited_users_details,
            status=status,
            is_mock=instance.is_mock,
            policy_version=instance.policy_version,
            current_policy_version=adapter.current_policy_version() if adapter else None,
            required_policy_version=adapter.required_policy_version(instance.compute_type) if adapter else None,
            policy_refresh_required=instance.policy_refresh_required(),
            exited_at=instance.exited_at,
            expires_at=instance.expires_at,
            platform_account_id=platform_account_id,
            platform_user=platform_user,
            onboarding_method=instance.onboarding_method,
            cfn_stack_name=instance.cfn_stack_name,
            region=instance.region,
            provider_identity=instance.provider_identity,
            provider_consent=adapter.consent_status(instance) if adapter else None,
            provider_trust=adapter.trust_status(instance) if adapter else None,
            provider_status=adapter.catalog.status if adapter else GA,
        )
        return response.to_dict()

    @staticmethod
    def serialize_list(instances: list[Infrastructure]) -> list[dict[str, Any]]:
        return [InfrastructureSerializer.serialize_instance(inst) for inst in instances]
