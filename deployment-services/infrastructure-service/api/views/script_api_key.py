import logging
import uuid

from api.cloud_providers.registry import adapter_for
from api.views.aws_availability import mock_script_rejection
from django.conf import settings
from django.db import models
from django.http import HttpRequest
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from shared.cloud_catalog import DEFAULT_PROVIDER

logger = logging.getLogger(__name__)


def _signed_account_id(request: HttpRequest):
    if not settings.ORGS_ENABLED:
        return None
    claim = getattr(request.user, 'account_id', None)
    try:
        return uuid.UUID(str(claim)) if claim else None
    except (ValueError, TypeError, AttributeError):
        return None


def _record_event(request: HttpRequest, key, infra, refused_infrastructure_id=None):
    from api.models.infrastructure import Infrastructure
    from api.models.policy_refresh_event import PolicyRefreshEvent
    from api.models.script_api_key import ScriptApiKey

    event = PolicyRefreshEvent.objects.create(
        user=key.user,
        infrastructure=infra,
        refused_infrastructure_id=refused_infrastructure_id,
        account_id=str(request.data.get('account_id'))[:64],
        caller_arn=str(request.data.get('caller_arn') or ''),
        script=str(request.data.get('script') or 'create_aws_role.sh')[:64],
        role_name=str(request.data.get('role_name') or '')[:128],
        policy_arn=str(request.data.get('policy_arn') or ''),
        policy_version=Infrastructure.parse_reported_policy_version(
            request.data.get('policy_version'), infra.cloud_provider if infra is not None else DEFAULT_PROVIDER,
        ),
    )
    ScriptApiKey.objects.filter(pk=key.pk).update(last_used_at=timezone.now())
    return event


def _is_current_org_owner(key, infra) -> bool:
    from api.models.membership import Membership
    from shared.enums.org_role import OrgRole

    if key.account_id is None or infra.organization_id is None:
        return False
    return Membership.objects.active().filter(
        organization_id=infra.organization_id, account_id=key.account_id, role=OrgRole.OWNER,
    ).exists()


class ScriptApiKeyResponseSerializer(serializers.Serializer):
    api_key = serializers.CharField(help_text="Per-user script API key (prefix lp_); shown only once")


class PolicyRefreshCallbackResponseSerializer(serializers.Serializer):
    status = serializers.CharField()
    event_id = serializers.UUIDField()


class CallbackErrorSerializer(serializers.Serializer):
    error = serializers.CharField()


@extend_schema(
    summary="Issue (or rotate) the per-user script API key",
    description=(
        "Mints the API key that authenticates customer-run refreshes (create_aws_role.sh with a "
        "script API key) back to Launchpad via the policy-refresh callback. Only a hash is stored; the plaintext is "
        "returned exactly once. Issuing again revokes all previously issued keys for the user."
    ),
    request=None,
    responses={201: ScriptApiKeyResponseSerializer, 404: CallbackErrorSerializer},
)
@csrf_exempt
@api_view(['POST'])
def script_api_key_issue(request: HttpRequest):
    from api.models.script_api_key import ScriptApiKey
    from api.models.user import User

    try:
        user = User.objects.get(id=request.user.id)
    except User.DoesNotExist:
        return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)

    plaintext = ScriptApiKey.issue(user, account_id=_signed_account_id(request))
    return Response({'api_key': plaintext}, status=status.HTTP_201_CREATED)


@extend_schema(
    summary="Policy-refresh callback from customer's AWS account",
    description=(
        "Called by app_scripts/create_aws_role.sh after an attributed refresh of LaunchpadDeploymentPolicy / "
        "the trust policy. Authenticated by the per-user script API key (X-API-Key header) so the "
        "platform records WHO ran the refresh, against which AWS account, and when."
    ),
    request={
        "type": "object",
        "required": ["account_id"],
        "properties": {
            "infra_id": {"type": "string", "format": "uuid", "description": "Optional infra UUID to link"},
            "account_id": {"type": "string", "description": "AWS Account ID the script ran against"},
            "caller_arn": {"type": "string", "description": "sts get-caller-identity ARN of whoever ran it"},
            "script": {"type": "string", "description": "Script name, e.g. create_aws_role.sh"},
            "role_name": {"type": "string"},
            "policy_arn": {"type": "string"},
            "policy_version": {
                "type": "integer",
                "description": "LaunchpadDeploymentPolicy version the script applied; absent on older scripts",
            },
        },
    },
    responses={201: PolicyRefreshCallbackResponseSerializer,
               400: CallbackErrorSerializer, 401: CallbackErrorSerializer,
               403: CallbackErrorSerializer},
)
@csrf_exempt
@api_view(['POST'])
@permission_classes([AllowAny])
def infrastructure_policy_refresh_callback(request: HttpRequest):
    from api.models.infrastructure import Infrastructure
    from api.models.script_api_key import ScriptApiKey

    key = ScriptApiKey.authenticate(request.headers.get('X-API-Key'))
    if key is None:
        return Response({'error': 'Invalid or missing API key'},
                        status=status.HTTP_401_UNAUTHORIZED)

    account_id = request.data.get('account_id')
    if not account_id:
        return Response({'error': 'account_id is required'}, status=status.HTTP_400_BAD_REQUEST)

    refused = mock_script_rejection(request.data)
    if refused is not None:
        return refused

    infra = None
    infra_id = request.data.get('infra_id')
    if infra_id:
        try:
            uuid.UUID(str(infra_id))
        except (ValueError, TypeError):
            infra_id = None
        else:
            if settings.ORGS_ENABLED:
                infra = Infrastructure.objects.filter(id=infra_id).first()
                if infra is None or not _is_current_org_owner(key, infra):
                    _record_event(request, key, None, refused_infrastructure_id=infra_id)
                    return Response({'error': 'Not the owner of this infrastructure'},
                                    status=status.HTTP_403_FORBIDDEN)
            else:
                infra = Infrastructure.objects.filter(id=infra_id, user=key.user).first()

    adapter = adapter_for(infra.cloud_provider if infra is not None else DEFAULT_PROVIDER)
    if infra is not None:
        if str(request.data.get('provider') or adapter.provider_id).lower() != adapter.provider_id:
            return Response({'error': 'provider does not match this infrastructure'},
                            status=status.HTTP_400_BAD_REQUEST)
        if infra.code and not adapter.binding_matches(infra, account_id):
            return Response({'error': f'account_id does not match this infrastructure\'s {adapter.label} account'},
                            status=status.HTTP_400_BAD_REQUEST)

    if infra is not None:
        from api.cloud_providers.adapters.base import OnboardingRejected

        try:
            adapter.apply_policy_refresh(infra, request.data)
        except OnboardingRejected as e:
            return Response(e.body, status=e.status_code)

    reported_version = adapter.parse_reported_policy_version(request.data.get('policy_version'))
    event = _record_event(request, key, infra)
    if infra is not None and reported_version is not None:
        Infrastructure.objects.filter(
            id=infra.id,
        ).filter(
            models.Q(policy_version__isnull=True) | models.Q(policy_version__lt=reported_version),
        ).update(policy_version=reported_version)
        from api.services.cert_bootstrap import maybe_reenqueue_after_policy_refresh
        maybe_reenqueue_after_policy_refresh(infra.id)
    logger.info(
        f"policy refresh recorded: user={key.user_id} account={account_id} "
        f"infra={infra_id} caller={event.caller_arn}"
    )
    body = {'status': 'recorded', 'event_id': str(event.id)}
    if infra is not None:
        # The trust the infrastructure now uses, only when this refresh was applied to it: the script
        # drops an infrastructure's old ExternalId only after seeing its keyless trust confirmed here.
        infra.refresh_from_db()
        trust_status = adapter.trust_status(infra)
        if trust_status:
            body['trust_mode'] = trust_status['mode']
        body.update(adapter.refresh_response_extras(infra, request.data))
    return Response(body,
                    status=status.HTTP_201_CREATED)
