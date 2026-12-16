"""The in-cluster agent's two endpoints (bring-your-own Kubernetes in agent mode).

Authenticated by the per-cluster agent token (Authorization: Bearer lpa_...), never a JWT; routed by
the gateway like the onboarding callback. Poll blocks a few seconds for a command (under the
gateway's proxy timeout); result records the answer. Bodies carry only Kubernetes REST payloads.
"""
from api.cloud_providers.byo import agent
from django.views.decorators.csrf import csrf_exempt
from rest_framework import serializers, status
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

NO_STORE = {"Cache-Control": "no-store"}


def _bearer(request) -> str:
    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


def _unauthorized():
    return Response({"error": "Unknown agent"}, status=status.HTTP_401_UNAUTHORIZED, headers=NO_STORE)


class PollSerializer(serializers.Serializer):
    infra_id = serializers.UUIDField()
    agent_version = serializers.CharField(max_length=32, required=False, default="")
    namespace = serializers.RegexField(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$", required=False, default="")


class ResultSerializer(serializers.Serializer):
    infra_id = serializers.UUIDField()
    command_id = serializers.CharField(max_length=64)
    status = serializers.IntegerField(min_value=0, max_value=999)
    body = serializers.JSONField(required=False, default=dict)
    error = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@csrf_exempt
def agent_poll(request):
    body = PollSerializer(data=request.data)
    if not body.is_valid():
        return Response({"error": "Invalid request", "details": body.errors}, status=status.HTTP_400_BAD_REQUEST)
    infra = agent.authenticate(body.validated_data["infra_id"], _bearer(request))
    if infra is None:
        return _unauthorized()
    agent.record_seen(infra, agent_version=body.validated_data["agent_version"], namespace=body.validated_data["namespace"])
    command = agent.next_command(infra)
    if command is None:
        return Response(status=status.HTTP_204_NO_CONTENT, headers=NO_STORE)
    return Response({"command": command}, status=status.HTTP_200_OK, headers=NO_STORE)


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@csrf_exempt
def agent_result(request):
    body = ResultSerializer(data=request.data)
    if not body.is_valid():
        return Response({"error": "Invalid request", "details": body.errors}, status=status.HTTP_400_BAD_REQUEST)
    infra = agent.authenticate(body.validated_data["infra_id"], _bearer(request))
    if infra is None:
        return _unauthorized()
    agent.record_seen(infra)
    data = body.validated_data
    payload = data["body"] if isinstance(data["body"], dict) else {"items": data["body"]}
    if not agent.complete_command(infra, data["command_id"], status=data["status"], body=payload, error=data["error"]):
        return Response({"error": "Unknown or finished command"}, status=status.HTTP_404_NOT_FOUND, headers=NO_STORE)
    return Response({"status": "recorded"}, status=status.HTTP_200_OK, headers=NO_STORE)
