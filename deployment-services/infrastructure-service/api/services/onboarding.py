import logging
import time

from django.utils import timezone

logger = logging.getLogger(__name__)


class OnboardingTokenClaimFailed(Exception):
    pass


class OnboardingAssumeRoleValueError(Exception):
    pass


class OnboardingAssumeRoleFailed(Exception):
    def __init__(self, exc_type_name: str):
        self.exc_type_name = exc_type_name
        super().__init__(exc_type_name)


class OnboardingFinishFailed(Exception):
    pass


def release_onboarding_token_claim(infra_id) -> None:
    from api.models.infrastructure import Infrastructure as InfraModel
    InfraModel.objects.filter(id=infra_id).update(onboarding_token_used_at=None)


def claim_and_authenticate(infra, mode=None):
    from api.cloud_providers.aws.authenticate import authenticate_infrastructure
    from api.models.infrastructure import Infrastructure as InfraModel

    claimed = InfraModel.objects.filter(
        id=infra.id, onboarding_token_used_at__isnull=True,
    ).update(onboarding_token_used_at=timezone.now())
    if claimed == 0:
        raise OnboardingTokenClaimFailed()

    last_exc = None
    for attempt in range(3):
        try:
            return authenticate_infrastructure(infra, mode) if mode else authenticate_infrastructure(infra)
        except ValueError as e:
            release_onboarding_token_claim(infra.id)
            raise OnboardingAssumeRoleValueError(str(e)) from e
        except Exception as e:
            last_exc = e
            logger.warning(
                f"Onboarding AssumeRole attempt {attempt + 1}/3 failed for infra {infra.id}: {e}"
            )
            if attempt < 2:
                time.sleep(2)

    release_onboarding_token_claim(infra.id)
    raise OnboardingAssumeRoleFailed(type(last_exc).__name__)


def write_policy_state(infra, *, policy_version=None, cfn_stack_name=None, sibling_targets=None) -> None:
    from api.models.infrastructure import Infrastructure as InfraModel

    target_ids = {infra.id} | set(sibling_targets or [])
    update_fields = {}
    if policy_version is not None:
        update_fields["policy_version"] = policy_version
    if cfn_stack_name is not None:
        update_fields["cfn_stack_name"] = cfn_stack_name
    if update_fields:
        InfraModel.objects.filter(id__in=target_ids).update(**update_fields)
        if policy_version is not None:
            from api.services.cert_bootstrap import maybe_reenqueue_after_policy_refresh
            for target_id in target_ids:
                maybe_reenqueue_after_policy_refresh(target_id)


def publish_infrastructure_identity(infra) -> None:
    """Re-sends the infrastructure (an upsert in application-service) after its provider_identity
    changed, e.g. a trust-mode switch, so application-service reaches it the new way."""
    try:
        from api.messaging.producer.producer import infra_producer
        infra_producer.publish_infra_created(
            user_id=infra.user_id, infra_id=infra.id, name=infra.name, cloud_provider=infra.cloud_provider,
            compute_type=infra.compute_type, max_cpu=infra.max_cpu, max_memory=infra.max_memory,
            code=infra.code, is_cloud_authenticated=infra.is_cloud_authenticated, is_mock=infra.is_mock,
            metadata=infra.metadata or {}, organization_id=infra.organization_id, region=infra.region,
            provider_identity=infra.provider_identity,
        )
    except Exception:
        logger.exception(f"failed to publish the updated identity of infra {infra.id}")


def finish_onboarding(infra, *, policy_version=None, cfn_stack_name=None, sibling_targets=None) -> dict:
    write_policy_state(
        infra, policy_version=policy_version, cfn_stack_name=cfn_stack_name,
        sibling_targets=sibling_targets,
    )

    try:
        from api.messaging.producer.producer import infra_producer
        infra_producer.publish_infra_created(
            user_id=infra.user_id,
            infra_id=infra.id,
            name=infra.name,
            cloud_provider=infra.cloud_provider,
            compute_type=infra.compute_type,
            max_cpu=infra.max_cpu,
            max_memory=infra.max_memory,
            code=infra.code,
            is_cloud_authenticated=True,
            is_mock=infra.is_mock,
            metadata=infra.metadata or {},
            organization_id=infra.organization_id, region=infra.region, provider_identity=infra.provider_identity,
        )
    except Exception:
        logger.exception(f"Onboarding completion failed to publish infra.created for {infra.id}")

    from api.services.infra_queue import InfraQueue
    try:
        logger.info(f"onboarding completed for infra {infra.id}")
        was_enqueued = InfraQueue.enqueue_provision(str(infra.id))
    except Exception:
        logger.exception(f"Onboarding completion enqueue failed for infra {infra.id}")
        release_onboarding_token_claim(infra.id)
        raise OnboardingFinishFailed() from None

    if not was_enqueued:
        return {'status': 'already_queued', 'infrastructure_id': str(infra.id), 'is_cloud_authenticated': True}
    return {'status': 'accepted', 'infrastructure_id': str(infra.id), 'is_cloud_authenticated': True}
