from api.models.infrastructure import Infrastructure
from botocore.exceptions import ClientError
from django.views.decorators.csrf import csrf_exempt
from rest_framework import serializers, status
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.permissions import AllowAny
from rest_framework.response import Response


class ExitStatusQuerySerializer(serializers.Serializer):
    infrastructure_id = serializers.UUIDField()


@api_view(['GET'])
@authentication_classes([])
@permission_classes([AllowAny])
@csrf_exempt
def infrastructure_exit_status(request):
    query = ExitStatusQuerySerializer(data=request.query_params)
    if not query.is_valid():
        return Response({"error": "Invalid request", "details": query.errors}, status=status.HTTP_400_BAD_REQUEST)

    infra = Infrastructure.objects.filter(id=query.validated_data["infrastructure_id"]).first()
    if infra is None:
        return Response({"error": "Infrastructure not found"}, status=status.HTTP_404_NOT_FOUND)

    return Response({
        "infrastructure_id": str(infra.id),
        "exited_at": infra.exited_at.isoformat() if infra.exited_at else None,
    }, status=status.HTTP_200_OK)


class ClusterAccessQuerySerializer(serializers.Serializer):
    infrastructure_id = serializers.UUIDField()


@api_view(['GET'])
@authentication_classes([])
@permission_classes([AllowAny])
@csrf_exempt
def infrastructure_cluster_access(request):
    """Short-lived Kubernetes API access (endpoint, CA, bearer) for application-service.

    Internal only: X-INTERNAL-TOKEN, never routed by the gateway. The provider credential stays
    in this service; the response carries only the cluster bearer and when it expires.
    """
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.registry import adapter_for
    from api.models.environment import Environment
    from api.services import provisioning_messages as msg
    from shared.cloud_catalog import KUBERNETES, compute_kind

    query = ClusterAccessQuerySerializer(data=request.query_params)
    if not query.is_valid():
        return Response({"error": "Invalid request", "details": query.errors}, status=status.HTTP_400_BAD_REQUEST)
    infra = Infrastructure.objects.filter(id=query.validated_data["infrastructure_id"]).first()
    adapter = adapter_for(infra.cloud_provider) if infra is not None else None
    if (
        infra is None or adapter is None or infra.is_mock or infra.exited_at is not None
        or not adapter.brokers_runtime(infra.compute_type) or compute_kind(infra.compute_type) != KUBERNETES
    ):
        return Response({"error": "Infrastructure not found"}, status=status.HTTP_404_NOT_FOUND)
    environment = Environment.objects.filter(infrastructure_id=infra.id).first()
    if not adapter.provisions_for_real(infra.compute_type):
        return Response({"error": msg.real_provisioning_off(adapter.label)}, status=status.HTTP_409_CONFLICT)
    if environment is None or not environment.cluster_arn:
        return Response({"error": msg.NO_CLUSTER}, status=status.HTTP_409_CONFLICT)
    try:
        access = adapter.cluster_access(infra, environment)
    except (ProvisioningUnavailable, ValueError) as e:
        return Response({"error": str(e)}, status=status.HTTP_409_CONFLICT)
    body = {key: access[key] for key in ("endpoint", "ca_data", "token", "expires_at")}
    if access.get("tls_server_name"):
        body["tls_server_name"] = access["tls_server_name"]
    return Response(body,
                    status=status.HTTP_200_OK, headers={"Cache-Control": "no-store"})


class AgentRelaySerializer(serializers.Serializer):
    infrastructure_id = serializers.UUIDField()
    method = serializers.ChoiceField(choices=["GET", "POST", "PUT", "PATCH", "DELETE"])
    path = serializers.RegexField(r"^/[A-Za-z0-9/._-]{1,1024}$")
    params = serializers.DictField(required=False, default=dict, child=serializers.CharField(max_length=1024))
    body = serializers.JSONField(required=False, allow_null=True, default=None)
    timeout = serializers.IntegerField(required=False, min_value=1, max_value=900, default=None, allow_null=True)


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@csrf_exempt
def infrastructure_agent_relay(request):
    """One Kubernetes REST call for application-service, over whichever transport the infrastructure's
    connect mode selects (byo/transport.py): the in-cluster agent for a cluster Launchpad cannot dial.
    Internal only: X-INTERNAL-TOKEN, never routed by the gateway. The answer is the cluster's status
    and JSON body; a transport failure is a 409 with the fixed message.
    """
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.byo.transport import connect_mode, transport_for
    from api.cloud_providers.registry import adapter_for
    from api.services import provisioning_messages as msg
    from shared.cloud_catalog import KUBERNETES, compute_kind

    body = AgentRelaySerializer(data=request.data)
    if not body.is_valid():
        return Response({"error": "Invalid request", "details": body.errors}, status=status.HTTP_400_BAD_REQUEST)
    data = body.validated_data
    infra = Infrastructure.objects.filter(id=data["infrastructure_id"]).first()
    adapter = adapter_for(infra.cloud_provider) if infra is not None else None
    if (
        infra is None or adapter is None or infra.is_mock or infra.exited_at is not None
        or not adapter.brokers_runtime(infra.compute_type) or compute_kind(infra.compute_type) != KUBERNETES
        or connect_mode(infra) != "agent"
    ):
        return Response({"error": "Infrastructure not found"}, status=status.HTTP_404_NOT_FOUND)
    if not adapter.provisions_for_real(infra.compute_type):
        return Response({"error": msg.real_provisioning_off(adapter.label)}, status=status.HTTP_409_CONFLICT)
    try:
        transport = transport_for(infra)
        if data.get("timeout"):
            transport.timeout = data["timeout"]
        cluster_status, cluster_body = transport.request(data["method"], data["path"], data["params"], data["body"])
    except (ProvisioningUnavailable, ValueError) as e:
        return Response({"error": str(e)}, status=status.HTTP_409_CONFLICT)
    return Response({"status": cluster_status, "body": cluster_body}, status=status.HTTP_200_OK,
                    headers={"Cache-Control": "no-store"})


class RuntimeOperationSerializer(serializers.Serializer):
    infrastructure_id = serializers.UUIDField()
    operation = serializers.RegexField(r"^[a-z_]{1,32}$")
    params = serializers.DictField(required=False, default=dict)


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@csrf_exempt
def infrastructure_runtime_operation(request):
    """Runs one allowlisted serverless-container operation (Cloud Run, Container Apps) for
    application-service. Internal only: X-INTERNAL-TOKEN, never routed by the gateway. The
    provider credential stays here; the response carries only the operation's normalized fields.
    """
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.registry import adapter_for
    from api.cloud_providers.runtime_operations import RuntimeOperationError
    from api.models.environment import Environment
    from api.services import provisioning_messages as msg
    from shared.cloud_catalog import compute_kind

    body = RuntimeOperationSerializer(data=request.data)
    if not body.is_valid():
        return Response({"error": "Invalid request", "details": body.errors}, status=status.HTTP_400_BAD_REQUEST)
    infra = Infrastructure.objects.filter(id=body.validated_data["infrastructure_id"]).first()
    adapter = adapter_for(infra.cloud_provider) if infra is not None else None
    if (
        infra is None or adapter is None or infra.is_mock or infra.exited_at is not None
        or not adapter.brokers_runtime(infra.compute_type)
        or compute_kind(infra.compute_type) not in adapter.runtime_operation_kinds(body.validated_data["operation"])
    ):
        return Response({"error": "Infrastructure not found"}, status=status.HTTP_404_NOT_FOUND)
    if not adapter.provisions_for_real(infra.compute_type):
        return Response({"error": msg.real_provisioning_off(adapter.label)}, status=status.HTTP_409_CONFLICT)
    environment = Environment.objects.filter(infrastructure_id=infra.id, status="ACTIVE").first()
    if environment is None:
        return Response({"error": msg.NO_ENVIRONMENT}, status=status.HTTP_409_CONFLICT)
    try:
        result = adapter.run_runtime_operation(
            infra, environment, body.validated_data["operation"], body.validated_data["params"],
        )
    except (ProvisioningUnavailable, RuntimeOperationError, ValueError) as e:
        return Response({"error": str(e)}, status=status.HTTP_409_CONFLICT)
    return Response(result, status=status.HTTP_200_OK, headers={"Cache-Control": "no-store"})


class SessionCredentialsSerializer(serializers.Serializer):
    infrastructure_id = serializers.UUIDField()
    purpose = serializers.ChoiceField(choices=["runtime", "build"], default="runtime")
    duration_seconds = serializers.IntegerField(min_value=900, max_value=3600, default=3600)
    policy = serializers.DictField(required=False)


@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
@csrf_exempt
def infrastructure_session_credentials(request):
    """Temporary cloud credentials for application-service, for infrastructures whose trust only this
    service can exercise (keyless: it alone holds the issuer's signing key). Internal only:
    X-INTERNAL-TOKEN plus SESSION_BROKER_TOKEN, never routed by the gateway. An optional session policy can only narrow them.
    """
    import hmac

    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.aws.trust import TrustUnavailable
    from api.cloud_providers.registry import adapter_for
    from api.services.oidc_issuer import OidcIssuerError
    from django.conf import settings

    # A second secret on top of X-INTERNAL-TOKEN (which every service holds): only
    # application-service has this one, so another compromised service cannot mint sessions.
    expected = settings.SESSION_BROKER_TOKEN
    presented = request.headers.get("X-Session-Broker-Token", "")
    if not expected or not hmac.compare_digest(presented.encode(), expected.encode()):
        return Response({"error": "Not found"}, status=status.HTTP_404_NOT_FOUND)

    body = SessionCredentialsSerializer(data=request.data)
    if not body.is_valid():
        return Response({"error": "Invalid request", "details": body.errors}, status=status.HTTP_400_BAD_REQUEST)
    infra = Infrastructure.objects.filter(id=body.validated_data["infrastructure_id"]).first()
    adapter = adapter_for(infra.cloud_provider) if infra is not None else None
    if (
        infra is None or adapter is None or infra.is_mock or infra.exited_at is not None
        or not infra.is_cloud_authenticated or not adapter.brokers_session_credentials(infra)
    ):
        return Response({"error": "Infrastructure not found"}, status=status.HTTP_404_NOT_FOUND)
    try:
        credentials = adapter.session_credentials(
            infra, purpose=body.validated_data["purpose"], duration_seconds=body.validated_data["duration_seconds"],
            policy=body.validated_data.get("policy"),
        )
    except (ProvisioningUnavailable, TrustUnavailable, OidcIssuerError, ValueError) as e:
        return Response({"error": str(e)}, status=status.HTTP_409_CONFLICT)
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code")
        return Response({"error": f"Launchpad could not assume the role ({code})", "code": code},
                        status=status.HTTP_502_BAD_GATEWAY)
    return Response(credentials, status=status.HTTP_200_OK, headers={"Cache-Control": "no-store"})
