import hashlib
import logging
import uuid
from datetime import date, timedelta

import boto3
from api.cloud_providers.aws.authenticate import authenticate_infrastructure
from api.common.envs.application import app_config
from api.models import Application, CostReport
from api.models.infrastructure import Infrastructure
from api.repositories.infrastructure import InfrastructureRepository
from api.services.org_authz import Capability, get_infra_with_capability, orgs_enabled
from api.services.policy_errors import PolicyRefreshRequiredError
from botocore.config import Config
from botocore.exceptions import ClientError
from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from shared.aws.cost_tags import TAG_APP_KEY, TAG_INFRA_KEY
from shared.enums.orchestrator import ComputeType
from shared.mode import DEMO_INFRASTRUCTURE_MESSAGE, is_dev_mode, is_production_deploy

logger = logging.getLogger(__name__)

CE_REGION = "us-east-1"

_ACCESS_DENIED_CODES = {"AccessDenied", "AccessDeniedException"}
_RETRY_LATER_CODES = {"LimitExceededException", "ThrottlingException", "DataUnavailableException"}
_TAG_NOT_ACTIVATED_CODES = {"ValidationException"}


class CostExplorerTemporarilyUnavailableError(Exception):
    pass


class CostExplorerNotEnabledError(ValueError):
    pass


NOT_CONNECTED_MESSAGE = (
    "Launchpad can't access this AWS account yet. Finish onboarding by running the setup "
    "script from the infrastructure page (or re-run it if the role was changed)."
)


class InfrastructureNotConnectedError(ValueError):
    pass


class CostAllocationTagsNotActivatedError(ValueError):
    pass


def validate_window(window_start: date, window_end: date) -> None:
    if window_start >= window_end:
        raise ValueError("window_start must be before window_end")
    max_days = settings.COST_QUERY_MAX_MONTHS * 31
    if (window_end - window_start).days > max_days:
        raise ValueError(f"Query window cannot exceed {settings.COST_QUERY_MAX_MONTHS} months")
    if window_end > timezone.now().date() + timedelta(days=1):
        raise ValueError("window_end cannot be in the future")


def _cached_report(infra, window_start: date, window_end: date, today: date):
    cached = CostReport.objects.filter(
        infrastructure=infra, window_start=window_start, window_end=window_end,
    ).first()
    if cached and cached.computed_on == today:
        return cached.payload
    return None


def get_infrastructure_costs(infra, window_start: date, window_end: date) -> dict:
    validate_window(window_start, window_end)
    if infra.is_mock and is_production_deploy():
        raise InfrastructureNotConnectedError(DEMO_INFRASTRUCTURE_MESSAGE)

    today = timezone.now().date()
    hit = _cached_report(infra, window_start, window_end, today)
    if hit is not None:
        return {**hit, "cached": True}

    with transaction.atomic():
        Infrastructure.objects.select_for_update().get(pk=infra.pk)

        hit = _cached_report(infra, window_start, window_end, today)
        if hit is not None:
            return {**hit, "cached": True}

        if is_dev_mode(app_config.mode) or infra.is_mock:
            payload = _mock_costs(infra, window_start, window_end)
        elif infra.compute_type == ComputeType.EKS:
            payload = _estimate_eks_costs(infra, window_start, window_end)
        else:
            payload = _actual_ecs_costs(infra, window_start, window_end)

        try:
            CostReport.objects.update_or_create(
                infrastructure=infra, window_start=window_start, window_end=window_end,
                defaults={"payload": payload, "computed_on": today},
            )
        except IntegrityError:
            hit = _cached_report(infra, window_start, window_end, today)
            if hit is None:
                raise
            return {**hit, "cached": True}

        CostReport.objects.filter(infrastructure=infra).exclude(computed_on=today).delete()

    return {**payload, "cached": False}


def _base_payload(infra, window_start: date, window_end: date) -> dict:
    return {
        "infrastructure_id": str(infra.id),
        "compute_type": infra.compute_type,
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
        "currency": "USD",
        "is_mock": False,
    }


def _mock_costs(infra, window_start: date, window_end: date) -> dict:
    days = (window_end - window_start).days
    scale = days / 30

    apps = []
    for app in Application.objects.filter(infrastructure_id=str(infra.id)).order_by("id"):
        seed = int(hashlib.sha256(f"{infra.id}:{app.id}".encode()).hexdigest()[:8], 16)
        apps.append({"app": app.name, "amount_usd": round((seed % 5000) / 100 * scale, 2), "source": "mock"})

    shared_seed = int(hashlib.sha256(str(infra.id).encode()).hexdigest()[:8], 16)
    payload = _base_payload(infra, window_start, window_end)
    payload.update({
        "apps": apps,
        "shared": {"amount_usd": round((shared_seed % 2000) / 100 * scale, 2), "source": "mock"},
        "tag_activation": {"activated": None, "reason": "mock_infrastructure"},
        "is_mock": True,
    })
    return payload


def _onboarding_pending(infra) -> bool:
    return bool(infra.onboarding_token_hash) and infra.onboarding_token_used_at is None


def _ce_client(infra):
    if _onboarding_pending(infra):
        raise InfrastructureNotConnectedError(NOT_CONNECTED_MESSAGE)
    try:
        credentials = authenticate_infrastructure(infra)
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") != "AccessDenied" or e.operation_name != "AssumeRole":
            raise
        raise InfrastructureNotConnectedError(NOT_CONNECTED_MESSAGE) from e
    return boto3.client(
        "ce",
        region_name=CE_REGION,
        aws_access_key_id=credentials["aws_access_key_id"],
        aws_secret_access_key=credentials["aws_secret_access_key"],
        aws_session_token=credentials.get("aws_session_token"),
        config=Config(connect_timeout=5, read_timeout=15, retries={"max_attempts": 2}),
    )


def _actual_ecs_costs(infra, window_start: date, window_end: date) -> dict:
    ce = _ce_client(infra)

    try:
        response = ce.get_cost_and_usage(
            TimePeriod={"Start": window_start.isoformat(), "End": window_end.isoformat()},
            Granularity="MONTHLY",
            Metrics=["UnblendedCost"],
            Filter={"Tags": {"Key": TAG_INFRA_KEY, "Values": [str(infra.id)]}},
            GroupBy=[{"Type": "TAG", "Key": TAG_APP_KEY}],
        )
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code", "")
        if code in _ACCESS_DENIED_CODES and "not enabled for cost explorer" in e.response.get("Error", {}).get("Message", "").lower():
            raise CostExplorerNotEnabledError(
                "AWS Cost Explorer is not enabled for this account. Open Billing and Cost "
                "Management → Cost Explorer once in the AWS console to enable it; data can "
                "take up to 24 hours to appear."
            ) from e
        if code in _ACCESS_DENIED_CODES:
            raise PolicyRefreshRequiredError(
                "Launchpad's IAM role in your AWS account is missing Cost Explorer "
                "permissions. Re-run the refresh policy script and try again.",
                denied_actions=["ce:GetCostAndUsage"],
            ) from e
        if code in _TAG_NOT_ACTIVATED_CODES:
            raise CostAllocationTagsNotActivatedError(
                "AWS Cost Explorer rejected the tagged cost query. The launchpad:app/"
                "launchpad:infra cost allocation tags may not be activated yet — a tag "
                "typically becomes activatable about 24 hours after its first use."
            ) from e
        if code in _RETRY_LATER_CODES:
            raise CostExplorerTemporarilyUnavailableError(
                f"AWS Cost Explorer is temporarily unable to serve this request ({code}). "
                "Try again shortly."
            ) from e
        raise

    app_totals: dict[str, float] = {}
    shared_total = 0.0
    for result in response.get("ResultsByTime", []):
        for group in result.get("Groups", []):
            raw_key = group["Keys"][0]
            tag_value = raw_key.split("$", 1)[1] if "$" in raw_key else ""
            amount = float(group["Metrics"]["UnblendedCost"]["Amount"])
            if tag_value:
                app_totals[tag_value] = app_totals.get(tag_value, 0.0) + amount
            else:
                shared_total += amount

    apps = [
        {"app": name, "amount_usd": round(amount, 2), "source": "actual"}
        for name, amount in sorted(app_totals.items())
    ]

    payload = _base_payload(infra, window_start, window_end)
    payload.update({
        "apps": apps,
        "shared": {
            "amount_usd": round(shared_total, 2),
            "source": "actual",
            "note": "May undercount ALB/NAT/VPC/cluster spend until this infrastructure's next terraform reconcile applies the launchpad:infra tag to them",
        },
        "tag_activation": _activate_cost_allocation_tags(ce),
    })
    return payload


def _activate_cost_allocation_tags(ce) -> dict:
    try:
        existing = ce.list_cost_allocation_tags(TagKeys=[TAG_INFRA_KEY, TAG_APP_KEY])
        statuses = {t["TagKey"]: t.get("Status") for t in existing.get("CostAllocationTags", [])}
        if statuses.get(TAG_INFRA_KEY) == "Active" and statuses.get(TAG_APP_KEY) == "Active":
            return {"activated": True, "reason": None}
    except ClientError as e:
        logger.warning(
            "Could not list cost allocation tag status, will still attempt activation: %s",
            e.response.get("Error", {}).get("Code", ""),
        )

    try:
        ce.update_cost_allocation_tags_status(
            CostAllocationTagsStatus=[
                {"TagKey": TAG_INFRA_KEY, "Status": "Active"},
                {"TagKey": TAG_APP_KEY, "Status": "Active"},
            ]
        )
        return {"activated": True, "reason": None}
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code", "")
        logger.warning("Could not activate cost allocation tags for cost attribution: %s", code)
        reason = "payer_account_required" if code in _ACCESS_DENIED_CODES else "activation_failed"
        return {"activated": False, "reason": reason}


def _estimate_eks_costs(infra, window_start: date, window_end: date) -> dict:
    hours = (window_end - window_start).days * 24

    apps = []
    for app in Application.objects.filter(infrastructure_id=str(infra.id)).order_by("id"):
        cpu_cost = app.alloted_cpu * settings.COST_ESTIMATE_VCPU_HOUR_USD * hours
        memory_cost = app.alloted_memory * settings.COST_ESTIMATE_GB_HOUR_USD * hours
        apps.append({"app": app.name, "amount_usd": round(cpu_cost + memory_cost, 2), "source": "estimate"})

    control_plane_cost = settings.COST_ESTIMATE_EKS_CONTROL_PLANE_HOUR_USD * hours

    payload = _base_payload(infra, window_start, window_end)
    payload.update({
        "apps": apps,
        "shared": {
            "amount_usd": round(control_plane_cost, 2),
            "source": "estimate",
            "note": "EKS control plane hourly rate; node/Fargate compute is counted per app above",
        },
        "tag_activation": {"activated": None, "reason": "eks_estimate_only"},
    })
    return payload


class CostService:
    def __init__(self):
        self.infra_repo = InfrastructureRepository()

    def get_costs(self, user_id, infra_id, months: int, actor=None) -> dict:
        infra = self._get_owned_infra(user_id, infra_id, actor)

        if not isinstance(months, int) or not (1 <= months <= settings.COST_QUERY_MAX_MONTHS):
            raise ValueError(f"months must be an integer between 1 and {settings.COST_QUERY_MAX_MONTHS}")

        window_end = timezone.now().date()
        window_start = window_end - timedelta(days=30 * months)
        return get_infrastructure_costs(infra, window_start, window_end)

    def _get_owned_infra(self, user_id, infra_id, actor=None):
        if orgs_enabled():
            return get_infra_with_capability(actor, infra_id, Capability.COSTS)
        try:
            uuid.UUID(str(infra_id))
        except ValueError:
            raise LookupError("Infrastructure not found")
        infra = self.infra_repo.get_by_id(user_id, infra_id)
        if not infra:
            raise LookupError("Infrastructure not found")
        if str(infra.user_id) != str(user_id):
            raise PermissionError("Only the infrastructure owner can view its costs")
        return infra
