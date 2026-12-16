import logging

from api.services.nuke_service import NukeService
from django.core.exceptions import ValidationError
from django.http import HttpRequest
from django.views.decorators.csrf import csrf_exempt
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

logger = logging.getLogger(__name__)

nuke_service = NukeService()


class NukeStartSerializer(serializers.Serializer):
    confirm_name = serializers.CharField(help_text="Must exactly match the infrastructure's current name")
    retain_snapshots = serializers.BooleanField(
        required=False, default=False,
        help_text="Keep final database snapshots (they keep billing). Default: no snapshots are kept.",
    )


class NukeStepSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    status = serializers.ChoiceField(
        choices=[
            "pending", "running", "success", "failed", "policy_refresh_required", "customer_action_required",
            "skipped",
        ],
    )
    detail = serializers.JSONField(allow_null=True)


class NukeLeftoverSerializer(serializers.Serializer):
    type = serializers.CharField()
    id = serializers.CharField()
    reason = serializers.CharField()


class TeardownResourceSerializer(serializers.Serializer):
    kind = serializers.CharField()
    type = serializers.CharField()
    id = serializers.CharField()
    name = serializers.CharField(allow_blank=True)
    location = serializers.CharField(allow_blank=True)
    billable = serializers.BooleanField()
    usd_per_day = serializers.FloatField(allow_null=True)
    owner = serializers.ChoiceField(choices=["terraform", "sweep", "access", "data"])
    status = serializers.ChoiceField(choices=["present", "deleted", "failed", "retained", "manual"])
    reason = serializers.CharField(allow_blank=True)
    manual_commands = serializers.ListField(child=serializers.CharField())
    link = serializers.CharField(allow_blank=True)


class TeardownPlanSerializer(serializers.Serializer):
    infrastructure_id = serializers.CharField()
    provider = serializers.CharField()
    options = serializers.DictField()
    resources = TeardownResourceSerializer(many=True)
    usd_per_day = serializers.FloatField()
    shared_with = serializers.ListField(child=serializers.CharField())
    legacy = serializers.BooleanField()


class NukeStatusSerializer(serializers.Serializer):
    infrastructure_id = serializers.CharField()
    status = serializers.ChoiceField(choices=["PENDING", "RUNNING", "FAILED", "COMPLETED"])
    phase = serializers.ChoiceField(choices=["PENDING", "DESTROYING", "SWEEPING", "VERIFYING", "ACCESS_REVOKED", "DELETED"])
    provider = serializers.CharField(allow_blank=True)
    options = serializers.DictField()
    steps = NukeStepSerializer(many=True)
    leftovers = NukeLeftoverSerializer(many=True)
    resources = TeardownResourceSerializer(many=True)
    report = serializers.DictField(help_text="verify/access reports; `certificate` once phase is DELETED")
    started_at = serializers.DateTimeField(allow_null=True)
    finished_at = serializers.DateTimeField(allow_null=True)


class ErrorSerializer(serializers.Serializer):
    error = serializers.CharField()


@extend_schema(
    summary="Start a Nuke infrastructure run",
    description=(
        "Owner-only. Destroys every resource Launchpad created for this infrastructure in the "
        "customer's AWS account — applications, databases (no final snapshot), custom domains, "
        "Terraform-managed infrastructure, and out-of-terraform leftovers — then verifies nothing "
        "is left. Unlike DELETE, does not refuse when applications or databases exist; it deletes "
        "them as part of the run. Requires typed-name confirmation. 409 if a run is already in "
        "progress; retrying a FAILED run resumes it, skipping steps that already succeeded."
    ),
    parameters=[OpenApiParameter("infra_id", OpenApiTypes.STR, OpenApiParameter.PATH)],
    request=NukeStartSerializer,
    responses={202: NukeStatusSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer},
    methods=["POST"],
)
@extend_schema(
    summary="Get the status of the current (or most recent) Nuke infrastructure run",
    description=(
        "Owner-only. Still answers after a COMPLETED run has deleted the Infrastructure row — the "
        "run record itself outlives it."
    ),
    parameters=[OpenApiParameter("infra_id", OpenApiTypes.STR, OpenApiParameter.PATH)],
    responses={200: NukeStatusSerializer, 403: ErrorSerializer, 404: ErrorSerializer},
    methods=["GET"],
)
@csrf_exempt
@api_view(['GET', 'POST'])
def infrastructure_nuke(request: HttpRequest, infra_id):
    try:
        if request.method == 'GET':
            result = nuke_service.get_status(
                user_id=request.user.id, infra_id=infra_id, actor=request.user,
            )
            if result is None:
                return Response({'error': 'Infrastructure not found'}, status=status.HTTP_404_NOT_FOUND)
            return Response(result, status=status.HTTP_200_OK)

        body = NukeStartSerializer(data=request.data)
        if not body.is_valid():
            return Response({'error': 'Invalid request', 'details': body.errors}, status=status.HTTP_400_BAD_REQUEST)
        result = nuke_service.start_nuke(
            user_id=request.user.id, infra_id=infra_id, confirm_name=body.validated_data['confirm_name'],
            actor=request.user, retain_snapshots=body.validated_data['retain_snapshots'],
        )
        if result is None:
            return Response({'error': 'Infrastructure not found'}, status=status.HTTP_404_NOT_FOUND)
        return Response(result, status=status.HTTP_202_ACCEPTED)
    except PermissionError as e:
        return Response({'error': str(e)}, status=status.HTTP_403_FORBIDDEN)
    except ValueError as e:
        return Response({'error': str(e)}, status=status.HTTP_409_CONFLICT)


@extend_schema(
    summary="Dry run: what deleting this infrastructure would remove",
    description=(
        "Owner-only, read-only. Lists every resource a deletion run would remove (cloud resources, "
        "Launchpad's access, Launchpad's own data, and customer-side steps such as a GitHub webhook), "
        "with an estimated cost per day. Nothing is changed. `retain_snapshots=true` previews keeping "
        "database snapshots."
    ),
    parameters=[
        OpenApiParameter("infra_id", OpenApiTypes.STR, OpenApiParameter.PATH),
        OpenApiParameter("retain_snapshots", OpenApiTypes.BOOL, OpenApiParameter.QUERY, required=False),
    ],
    responses={200: TeardownPlanSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer},
)
@api_view(['GET'])
def infrastructure_nuke_plan(request: HttpRequest, infra_id):
    retain = str(request.query_params.get("retain_snapshots", "")).lower() in ("1", "true", "yes")
    try:
        result = nuke_service.plan(user_id=request.user.id, infra_id=infra_id, retain_snapshots=retain, actor=request.user)
    except PermissionError as e:
        return Response({'error': str(e)}, status=status.HTTP_403_FORBIDDEN)
    except ValueError as e:
        return Response({'error': str(e)}, status=status.HTTP_409_CONFLICT)
    if result is None:
        return Response({'error': 'Infrastructure not found'}, status=status.HTTP_404_NOT_FOUND)
    return Response(result, status=status.HTTP_200_OK)


@extend_schema(
    summary="Get the customer-run removal command for what only you can delete",
    description=(
        "Owner-only, after a completed run whose certificate lists customer-side items. Mints a "
        "run-scoped token (rotating any earlier one; valid 30 days) and returns the ready-to-run "
        "command; the script removes those items and posts its verifier report back."
    ),
    parameters=[OpenApiParameter("infra_id", OpenApiTypes.STR, OpenApiParameter.PATH)],
    responses={200: OpenApiTypes.OBJECT, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer},
)
@api_view(['POST'])
def infrastructure_nuke_report_token(request: HttpRequest, infra_id):
    from api.services.customer_report import ReportRejected

    origin = request.data.get("origin") if isinstance(request.data, dict) else None
    try:
        result = nuke_service.issue_report_token(request.user.id, infra_id, origin=origin, actor=request.user)
    except PermissionError as e:
        return Response({'error': str(e)}, status=status.HTTP_403_FORBIDDEN)
    except ReportRejected as e:
        return Response({'error': str(e)}, status=e.status_code)
    if result is None:
        return Response({'error': 'Infrastructure not found'}, status=status.HTTP_404_NOT_FOUND)
    return Response(result, status=status.HTTP_200_OK)


@extend_schema(
    summary="Customer-run verifier report (token-authenticated callback)",
    description=(
        "Posted by the provider's removal script: header X-Launchpad-Report-Token, body "
        "{infra_id, report} where report is the script's --verify --json output. No user JWT."
    ),
    responses={200: OpenApiTypes.OBJECT, 400: ErrorSerializer, 401: ErrorSerializer},
)
@csrf_exempt
@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def infrastructure_nuke_customer_report(request: HttpRequest):
    from api.services.customer_report import ReportRejected, accept_report

    body = request.data if isinstance(request.data, dict) else {}
    try:
        result = accept_report(body.get("infra_id"), request.headers.get("X-Launchpad-Report-Token", ""), body.get("report"))
    except ReportRejected as e:
        return Response({'error': str(e)}, status=e.status_code)
    except (ValueError, ValidationError):
        return Response({'error': 'infra_id must be a UUID'}, status=status.HTTP_400_BAD_REQUEST)
    return Response(result, status=status.HTTP_200_OK)
