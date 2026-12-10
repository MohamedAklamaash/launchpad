import logging
import secrets

import boto3
from api.cloud_providers.aws.iam_policy import generate as cfn_generate
from api.cloud_providers.aws.iam_policy.live_diff import ROLE_NAME
from api.repositories.infrastructure import InfrastructureRepository
from api.services.infrastructure import InfrastructureService
from api.services.org_authz import Capability, get_infra_with_capability, orgs_enabled
from botocore.config import Config
from botocore.exceptions import ClientError
from shared.enums.orchestrator import ComputeType, OnboardingMethod

logger = logging.getLogger(__name__)

CFN_STACK_REGION = "us-east-1"

MANAGED_BY_TAG_KEY = "launchpad:managed-by"
MANAGED_BY_TAG_VALUE = "cloudformation"
POLICY_VERSION_TAG_KEY = "launchpad:policy-version"
COMPUTE_TYPES_TAG_KEY = "launchpad:compute-types"
STACK_NAME_TAG_KEY = "launchpad:cfn-stack-name"

_CLIENT_CONFIG = Config(connect_timeout=5, read_timeout=8, retries={"max_attempts": 2})


class CfnOnboardingNotFound(Exception):
    pass


class CfnOnboardingForbidden(Exception):
    pass


class CfnOnboardingRoleNotTagged(Exception):
    pass


class CfnOnboardingMockUnsupported(Exception):
    pass


class CfnOnboardingNotCloudFormation(Exception):
    pass


class CfnOnboardingUnavailable(Exception):
    def __init__(self, exc_type_name: str):
        self.exc_type_name = exc_type_name
        super().__init__(exc_type_name)


def _iam_client_for(credentials):
    return boto3.client(
        "iam",
        aws_access_key_id=credentials["aws_access_key_id"],
        aws_secret_access_key=credentials["aws_secret_access_key"],
        aws_session_token=credentials.get("aws_session_token"),
        region_name=CFN_STACK_REGION,
        config=_CLIENT_CONFIG,
    )


def _cloudformation_client_for(credentials):
    return boto3.client(
        "cloudformation",
        aws_access_key_id=credentials["aws_access_key_id"],
        aws_secret_access_key=credentials["aws_secret_access_key"],
        aws_session_token=credentials.get("aws_session_token"),
        region_name=CFN_STACK_REGION,
        config=_CLIENT_CONFIG,
    )


def _role_tags(iam) -> dict:
    tags = iam.list_role_tags(RoleName=ROLE_NAME)["Tags"]
    return {t["Key"]: t["Value"] for t in tags}


def widest_compute_type(compute_types) -> str:
    return ComputeType.EKS if ComputeType.EKS in compute_types else ComputeType.ECS_FARGATE


def _template_body_for(compute_type: str) -> str:
    path = cfn_generate.CFN_TEMPLATE_PATHS[compute_type]
    return path.read_text()


class CfnOnboardingService:
    def __init__(self):
        self.repo = InfrastructureRepository()
        self.infra_service = InfrastructureService()

    def _get_owned_infra(self, user_id, infra_id, actor=None):
        import uuid

        if orgs_enabled():
            try:
                return get_infra_with_capability(actor, infra_id, Capability.MANAGE_INFRASTRUCTURE)
            except LookupError:
                raise CfnOnboardingNotFound() from None
            except PermissionError:
                raise CfnOnboardingForbidden() from None

        try:
            uuid.UUID(str(infra_id))
        except (ValueError, TypeError):
            raise CfnOnboardingNotFound()
        infra = self.repo.get_by_id(user_id, infra_id)
        if not infra:
            raise CfnOnboardingNotFound()
        if str(infra.user_id) != str(user_id):
            raise CfnOnboardingForbidden()
        return infra

    def _cfn_siblings(self, infra):
        from api.models.infrastructure import Infrastructure as InfraModel

        return list(
            InfraModel.objects.filter(
                code=infra.code,
                onboarding_method=OnboardingMethod.CLOUDFORMATION,
                is_cloud_authenticated=True,
            ).exclude(id=infra.id).values_list("id", flat=True)
        )

    def verify(self, *, user_id, infra_id, actor=None) -> dict:
        from api.models.infrastructure import Infrastructure as InfraModel

        infra = self._get_owned_infra(user_id, infra_id, actor)

        if infra.is_mock:
            raise CfnOnboardingMockUnsupported()

        credentials = self.infra_service.claim_and_authenticate(infra)

        try:
            iam = _iam_client_for(credentials)
            tags = _role_tags(iam)
        except ClientError as e:
            self.infra_service.release_onboarding_token_claim(infra.id)
            logger.warning("cfn-verify ListRoleTags failed for infra %s: %s", infra.id, type(e).__name__)
            raise CfnOnboardingUnavailable(type(e).__name__) from e

        if tags.get(MANAGED_BY_TAG_KEY) != MANAGED_BY_TAG_VALUE:
            self.infra_service.release_onboarding_token_claim(infra.id)
            raise CfnOnboardingRoleNotTagged()

        reported_policy_version = InfraModel.parse_reported_policy_version(tags.get(POLICY_VERSION_TAG_KEY))
        stack_name = tags.get(STACK_NAME_TAG_KEY) or None

        if stack_name:
            try:
                cfn = _cloudformation_client_for(credentials)
                cfn.describe_stacks(StackName=stack_name)
            except Exception as e:
                logger.warning(
                    "cfn-verify best-effort DescribeStacks failed for infra %s stack %s: %s",
                    infra.id, stack_name, type(e).__name__,
                )

        InfraModel.objects.filter(id=infra.id).update(onboarding_method=OnboardingMethod.CLOUDFORMATION)
        sibling_ids = self._cfn_siblings(infra)

        result = self.infra_service.finish_onboarding(
            infra,
            policy_version=reported_policy_version,
            cfn_stack_name=stack_name,
            sibling_targets=sibling_ids,
        )
        result["policy_version"] = reported_policy_version
        result["cfn_stack_name"] = stack_name
        return result

    def refresh(self, *, user_id, infra_id, actor=None) -> dict:
        from api.cloud_providers.aws.authenticate import assume_role_credentials_only
        from api.models.infrastructure import Infrastructure as InfraModel

        infra = self._get_owned_infra(user_id, infra_id, actor)

        if infra.is_mock:
            raise CfnOnboardingMockUnsupported()
        if infra.onboarding_method != OnboardingMethod.CLOUDFORMATION:
            raise CfnOnboardingNotCloudFormation()

        try:
            credentials = assume_role_credentials_only(infra)
        except Exception as e:
            logger.warning("cfn-refresh AssumeRole failed for infra %s: %s", infra.id, type(e).__name__)
            raise CfnOnboardingUnavailable(type(e).__name__) from e

        try:
            iam = _iam_client_for(credentials)
            tags = _role_tags(iam)
        except ClientError as e:
            logger.warning("cfn-refresh ListRoleTags failed for infra %s: %s", infra.id, type(e).__name__)
            raise CfnOnboardingUnavailable(type(e).__name__) from e

        if tags.get(MANAGED_BY_TAG_KEY) != MANAGED_BY_TAG_VALUE:
            raise CfnOnboardingRoleNotTagged()

        stack_name = tags.get(STACK_NAME_TAG_KEY) or infra.cfn_stack_name
        if not stack_name:
            raise CfnOnboardingUnavailable("StackNameUnknown")
        live_policy_version = InfraModel.parse_reported_policy_version(tags.get(POLICY_VERSION_TAG_KEY))

        sibling_ids = self._cfn_siblings(infra)
        self.infra_service.write_policy_state(
            infra, policy_version=live_policy_version, cfn_stack_name=stack_name,
            sibling_targets=sibling_ids,
        )

        sibling_compute_types = {infra.compute_type}
        if sibling_ids:
            sibling_compute_types |= set(
                InfraModel.objects.filter(id__in=sibling_ids).values_list("compute_type", flat=True)
            )
        target_compute_type = widest_compute_type(sibling_compute_types)
        template_body = _template_body_for(target_compute_type)

        try:
            cfn = _cloudformation_client_for(credentials)
            response = cfn.create_change_set(
                StackName=stack_name,
                TemplateBody=template_body,
                UsePreviousTemplate=False,
                Parameters=[
                    {"ParameterKey": "ExternalIds", "UsePreviousValue": True},
                    {"ParameterKey": "LaunchpadPlatformAccountId", "UsePreviousValue": True},
                    {"ParameterKey": "LaunchpadPlatformUser", "UsePreviousValue": True},
                ],
                Capabilities=["CAPABILITY_NAMED_IAM"],
                ChangeSetName=f"launchpad-refresh-{secrets.token_hex(8)}",
                ChangeSetType="UPDATE",
            )
        except ClientError as e:
            logger.warning("cfn-refresh CreateChangeSet failed for infra %s: %s", infra.id, type(e).__name__)
            raise CfnOnboardingUnavailable(type(e).__name__) from e

        review_url = (
            f"https://{CFN_STACK_REGION}.console.aws.amazon.com/cloudformation/home"
            f"?region={CFN_STACK_REGION}#/stacks/changeset/review"
            f"?stackId={response['StackId']}&changeSetId={response['Id']}"
        )
        return {
            "infrastructure_id": str(infra.id),
            "stack_name": stack_name,
            "change_set_id": response["Id"],
            "target_compute_type": target_compute_type,
            "review_url": review_url,
        }
