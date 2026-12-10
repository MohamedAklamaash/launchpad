from typing import Any

from api.cloud_providers.aws.platform_principal import platform_account_and_user
from api.models.infrastructure import Infrastructure
from api.services.provider_policy import current_policy_version, required_policy_version
from api.types.infrastructure import InfrastructureResponse
from django.conf import settings
from shared.cloud_catalog import GA, get_provider
from shared.enums.cloud_provider import CloudProvider


class InfrastructureSerializer:
    @staticmethod
    def serialize_instance(instance: Infrastructure) -> dict[str, Any]:
        if instance.cloud_provider == CloudProvider.AWS:
            platform_account_id, platform_user = platform_account_and_user()
        else:
            platform_account_id, platform_user = None, None
        provider = get_provider(instance.cloud_provider)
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
            current_policy_version=current_policy_version(instance.cloud_provider),
            required_policy_version=required_policy_version(instance.cloud_provider, instance.compute_type),
            policy_refresh_required=instance.policy_refresh_required(),
            exited_at=instance.exited_at,
            platform_account_id=platform_account_id,
            platform_user=platform_user,
            onboarding_method=instance.onboarding_method,
            cfn_stack_name=instance.cfn_stack_name,
            region=instance.region,
            provider_identity=instance.provider_identity,
            provider_status=provider.status if provider else GA,
        )
        return response.to_dict()

    @staticmethod
    def serialize_list(instances: list[Infrastructure]) -> list[dict[str, Any]]:
        return [InfrastructureSerializer.serialize_instance(inst) for inst in instances]
