import logging
import time
from typing import ClassVar

import boto3
from api.cloud_providers.aws.authenticate import authenticate_infrastructure
from api.common.envs.application import app_config
from api.models.database import Database
from api.models.environment import Environment
from api.models.infrastructure import Infrastructure
from api.models.nuke_run import NukeRun
from api.services.cfn_onboarding import CFN_STACK_REGION
from api.services.notification import NotificationService
from api.services.nuke_deployment_role import (
    _cfn_console_url,
    _cfn_last_infra_detail,
    _manage_deployment_role,
)
from api.services.nuke_errors import (
    PolicyRefreshRequiredForNuke,
    _raise_if_access_denied,
)
from api.services.nuke_leftovers import (
    _cluster_log_group_names,
    _codebuild_project_name,
    _codebuild_role_name,
    _delete_app_log_groups,
    _delete_cluster_log_groups,
    _delete_codebuild_resources,
    _delete_tagged_task_definitions,
)
from api.services.nuke_state_backend import (
    _manage_state_backend,
    _own_lock_ids,
    _state_names,
)
from api.services.terraform_worker import TerraformWorker, _capped_error
from botocore.exceptions import ClientError
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from shared.aws.app_security_group import app_security_group_name
from shared.aws.cost_tags import TAG_INFRA_KEY
from shared.mode import is_dev_mode
from shared.resilience.http_client import ResilientHttpClient

logger = logging.getLogger(__name__)

__all__ = (
    "NukeWorker",
    "PolicyRefreshRequiredForNuke",
    "_NukeContext",
    "_cfn_console_url",
    "_cfn_last_infra_detail",
    "_cleanup_database_snapshots",
    "_delete_cluster_log_groups",
    "_delete_tagged_task_definitions",
    "_is_deleted_tombstone",
    "_manage_deployment_role",
    "_manage_state_backend",
    "_own_state_leftovers",
    "_run_terraform_teardown",
    "_tagged_leftovers",
    "_untagged_leftovers",
    "_verify_nothing_left",
)
audit_logger = logging.getLogger("audit.nuke")

_SNAPSHOT_NOT_FOUND_CODES = {"DBSnapshotNotFound", "DBSnapshotNotFoundFault", "DBClusterSnapshotNotFoundFault"}


_LEGACY_STEP_PHASES = {
    "terraform_teardown": "DESTROYING", "leftovers": "SWEEPING", "state_backend": "SWEEPING",
    "verify": "VERIFYING", "deployment_role": "ACCESS_REVOKED",
}


def _legacy_certificate(infra, run) -> dict:
    role = (run.step("deployment_role") or {}).get("detail") or {}
    customer_step = isinstance(role, dict) and role.get("action") == "customer_delete_required"
    mock = bool(infra.is_mock) or is_dev_mode(app_config.mode)
    return {
        "infrastructure_id": str(infra.id), "infrastructure_name": infra.name, "provider": infra.cloud_provider,
        "account": infra.code, "region": infra.region or "", "issued_at": timezone.now().isoformat(),
        "checker": "launchpad", "checked_scopes": [], "deleted": 0, "retained": [],
        "manual": [{"kind": "aws:iam_role", "type": "aws:iam_role", "id": "LaunchpadDeploymentRole", "status": "manual",
                    "owner": "access", "billable": False, "link": role.get("console_url", ""),
                    "reason": "delete the role from your account", "manual_commands": []}] if customer_step else [],
        "usd_per_day_remaining": 0.0, "nothing_billable_left": not run.leftovers,
        "access_removed": not customer_step, "simulated": mock,
    }


def _park_environment_error(infra_id: str, message: str) -> None:
    Environment.objects.filter(infrastructure_id=infra_id).update(
        status="ERROR", error_message=_capped_error(message),
    )


class NukeWorker:
    @staticmethod
    def run(infra_id: str) -> None:
        try:
            infra = Infrastructure.objects.get(id=infra_id)
        except Infrastructure.DoesNotExist:
            logger.error(f"Nuke: infrastructure {infra_id} not found; nothing to do")
            return

        run = NukeRun.objects.filter(infrastructure_id=infra_id).order_by('-created_at').first()
        if not run:
            logger.error(f"Nuke: no NukeRun row for {infra_id}; refusing to run untracked")
            return

        from api.cloud_providers.registry import adapter_for
        from api.services.teardown_orchestrator import TeardownOrchestrator

        port = adapter_for(infra.cloud_provider).teardown(infra)
        if not port.legacy_nuke:
            TeardownOrchestrator(infra, run, port).run_all()
            return

        run.status = 'RUNNING'
        if not run.started_at:
            run.started_at = timezone.now()
        run.save(update_fields=['status', 'started_at', 'updated_at'])

        ctx = _NukeContext(infra=infra, run=run)
        for key, step_fn, resumable in ctx.STEPS:
            if key == "deployment_role" and run.leftovers:
                run.set_step(key, "skipped", {
                    "reason": "resources remain; access kept so a retry can remove them",
                })
                run.save(update_fields=["steps", "updated_at"])
                break
            if not NukeWorker._run_step(ctx, key, step_fn, resumable):
                return

        if run.leftovers:
            run.status = 'FAILED'
            run.finished_at = timezone.now()
            run.save(update_fields=['status', 'finished_at', 'updated_at'])
            _park_environment_error(infra_id, f"{len(run.leftovers)} resource(s) still present after nuke")
            NukeWorker._notify_failure(infra, f"{len(run.leftovers)} resource(s) still present after nuke")
            return

        NukeWorker._finalize_success(infra, run)

    @staticmethod
    def _run_step(ctx: "_NukeContext", key: str, step_fn, resumable: bool) -> bool:
        run = ctx.run
        existing = run.step(key)
        if resumable and existing and existing['status'] == 'success':
            return True

        run.phase = _LEGACY_STEP_PHASES.get(key, run.phase)
        run.set_step(key, 'running', None)
        run.save(update_fields=['steps', 'phase', 'updated_at'])
        try:
            detail = step_fn(ctx)
        except PolicyRefreshRequiredForNuke as e:
            run.set_step(key, 'policy_refresh_required', str(e))
            run.status = 'FAILED'
            run.finished_at = timezone.now()
            run.save(update_fields=['steps', 'status', 'finished_at', 'updated_at'])
            _park_environment_error(str(ctx.infra.id), f"{key}: policy refresh required")
            NukeWorker._notify_failure(ctx.infra, f"{key}: policy refresh required")
            return False
        except Exception as e:
            logger.exception(f"Nuke step {key} failed for {ctx.infra.id}")
            run.set_step(key, 'failed', str(e))
            run.status = 'FAILED'
            run.finished_at = timezone.now()
            run.save(update_fields=['steps', 'status', 'finished_at', 'updated_at'])
            _park_environment_error(str(ctx.infra.id), f"{key}: {e}")
            NukeWorker._notify_failure(ctx.infra, f"{key}: {e}")
            return False

        run.set_step(key, 'success', detail)
        run.save(update_fields=['steps', 'leftovers', 'updated_at'])
        return True

    @staticmethod
    def _finalize_success(infra: Infrastructure, run: NukeRun) -> None:
        from api.services.platform_dns.teardown import has_live_dns_state

        infra_id = str(infra.id)
        if has_live_dns_state(infra_id):
            run.leftovers.append({
                "type": "platform_dns", "id": infra_id,
                "reason": "platform DNS records for this infrastructure are still live",
            })
            run.status = 'FAILED'
            run.finished_at = timezone.now()
            run.save(update_fields=['leftovers', 'status', 'finished_at', 'updated_at'])
            _park_environment_error(infra_id, "platform DNS records are still live")
            NukeWorker._notify_failure(infra, "platform DNS records are still live")
            return

        run.status = 'COMPLETED'
        run.phase = 'DELETED'
        run.finished_at = timezone.now()
        run.report["certificate"] = _legacy_certificate(infra, run)
        run.save(update_fields=['status', 'phase', 'report', 'finished_at', 'updated_at'])

        user_id, name = infra.user_id, infra.name
        with transaction.atomic():
            Environment.objects.filter(infrastructure_id=infra_id).delete()
            infra.delete()

        try:
            from api.messaging.producer.producer import infra_producer
            infra_producer.publish_infrastructure_deleted(user_id=user_id, infra_id=infra_id)
        except Exception:
            logger.exception(f"Nuke: failed to publish infrastructure.deleted for {infra_id}")

        try:
            NotificationService.send_destroy_success(
                str(user_id), infra_id, name, manual_step_url=NukeWorker._manual_step_url(run),
            )
        except Exception:
            logger.exception(f"Nuke: failed to notify success for {infra_id}")
        audit_logger.info("nuke completed", extra={"infrastructure_id": infra_id, "user_id": str(user_id)})

    @staticmethod
    def _manual_step_url(run: NukeRun) -> str | None:
        step = run.step("deployment_role") or {}
        detail = step.get("detail") or {}
        if isinstance(detail, dict) and detail.get("action") == "customer_delete_required":
            return detail.get("console_url")
        return None

    @staticmethod
    def _notify_failure(infra: Infrastructure, error: str) -> None:
        try:
            NotificationService.send_destroy_failure(
                str(infra.user_id), str(infra.id), infra.name, _capped_error(error),
            )
        except Exception:
            logger.exception(f"Nuke: failed to notify failure for {infra.id}")
        audit_logger.error("nuke failed", extra={"infrastructure_id": str(infra.id), "error": error})


class _NukeContext:
    def __init__(self, infra: Infrastructure, run: NukeRun):
        self.infra = infra
        self.run = run
        self.mock = bool(infra.is_mock) or is_dev_mode(app_config.mode)
        self._credentials = None

    @property
    def region(self) -> str:
        return (self.infra.metadata or {}).get("aws_region", "us-west-2")

    @property
    def account_id(self) -> str:
        return self.infra.code

    def credentials(self) -> dict:
        if self._credentials is None:
            self._credentials = authenticate_infrastructure(self.infra)
            self.infra.refresh_from_db()
        return self._credentials

    def boto_client(self, service: str, region: str | None = None):
        creds = self.credentials()
        return boto3.client(
            service, region_name=region or self.region,
            aws_access_key_id=creds.get("aws_access_key_id"),
            aws_secret_access_key=creds.get("aws_secret_access_key"),
            aws_session_token=creds.get("aws_session_token"),
        )

    def cfn_client(self):
        creds = self.credentials()
        return boto3.client(
            "cloudformation", region_name=CFN_STACK_REGION,
            aws_access_key_id=creds.get("aws_access_key_id"),
            aws_secret_access_key=creds.get("aws_secret_access_key"),
            aws_session_token=creds.get("aws_session_token"),
        )

    def step_apps(self) -> dict:
        return _nuke_applications(str(self.infra.id))

    def step_custom_domains(self) -> dict:
        return _teardown_custom_domains(self)

    def step_databases(self) -> dict:
        return _cleanup_database_snapshots(self)

    def step_terraform_teardown(self) -> dict:
        return _run_terraform_teardown(self)

    def step_leftovers(self) -> dict:
        return _cleanup_out_of_terraform_leftovers(self)

    def step_state_backend(self) -> dict:
        return _manage_state_backend(self)

    def step_verify(self) -> dict:
        return _verify_nothing_left(self)

    def step_deployment_role(self) -> dict:
        return _manage_deployment_role(self)

    STEPS: ClassVar = [
        ("apps", lambda ctx: ctx.step_apps(), True),
        ("custom_domains", lambda ctx: ctx.step_custom_domains(), True),
        ("databases", lambda ctx: ctx.step_databases(), True),
        ("terraform_teardown", lambda ctx: ctx.step_terraform_teardown(), True),
        ("leftovers", lambda ctx: ctx.step_leftovers(), False),
        ("state_backend", lambda ctx: ctx.step_state_backend(), False),
        ("verify", lambda ctx: ctx.step_verify(), False),
        ("deployment_role", lambda ctx: ctx.step_deployment_role(), False),
    ]


CUSTOM_DOMAIN_TEARDOWN_TIMEOUT_SECONDS = 25 * 60
CUSTOM_DOMAIN_TEARDOWN_POLL_SECONDS = 30


def _teardown_custom_domains(ctx: "_NukeContext") -> dict:
    """Custom domains own resources Terraform does not: a CloudFront distribution, a us-east-1
    certificate and records in the customer's zone. Their teardown is asynchronous (a distribution
    must be disabled and deployed before it can be deleted), so this step repeats it until every
    domain is DISABLED, and fails, before the deployment role is touched, if they are not."""
    from api.models.custom_domain import CustomDomain
    from api.services.custom_domain_service import CustomDomainService

    service = CustomDomainService()
    pending = CustomDomain.objects.filter(infrastructure=ctx.infra).exclude(status='DISABLED')
    total = pending.count()
    deadline = time.monotonic() + (0 if ctx.mock else CUSTOM_DOMAIN_TEARDOWN_TIMEOUT_SECONDS)
    while True:
        service.teardown_for_infrastructure(ctx.infra)
        left = sorted(pending.values_list("hostname", flat=True))
        if not left:
            return {"removed": total}
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"custom domain(s) still being removed: {', '.join(left)}. Their CloudFront distributions "
                "take several minutes to disable; run the nuke again shortly"
            )
        time.sleep(CUSTOM_DOMAIN_TEARDOWN_POLL_SECONDS)


def _nuke_applications(infra_id: str) -> dict:
    client = ResilientHttpClient(
        name="ApplicationServiceNukeClient", base_url=settings.APPLICATION_SERVICE_URL, timeout=600,
    )
    try:
        response = client.post(
            "/api/v1/internal/applications/nuke/",
            json={"infrastructure_id": infra_id},
            headers={"X-INTERNAL-TOKEN": settings.INTERNAL_AUTH_TOKEN},
            timeout=(5, 600),
        )
    except Exception as e:
        raise RuntimeError(f"application-service unreachable: {e}") from e

    if response.status_code >= 300:
        raise RuntimeError(
            f"application-service refused the nuke call (HTTP {response.status_code}): {response.text[:300]}"
        )
    result = response.json()
    if result.get("errors"):
        raise RuntimeError(f"{len(result['errors'])} application(s) failed cleanup: {result['errors']}")
    return result


def _cleanup_database_snapshots(ctx: _NukeContext) -> dict:
    rows = list(Database.objects.filter(environment__infrastructure_id=ctx.infra.id))
    if ctx.mock:
        return {"snapshots_deleted": 0, "mock": True, "databases": len(rows)}

    deleted = []
    if rows:
        rds = ctx.boto_client("rds")
        for db in rows:
            if db.engine == "redis" or not db.final_snapshot_id:
                continue
            try:
                if db.engine == "docdb":
                    rds.delete_db_cluster_snapshot(DBClusterSnapshotIdentifier=db.final_snapshot_id)
                else:
                    rds.delete_db_snapshot(DBSnapshotIdentifier=db.final_snapshot_id)
                deleted.append(db.final_snapshot_id)
            except ClientError as e:
                _raise_if_access_denied(e)
                code = e.response.get("Error", {}).get("Code", "")
                if code not in _SNAPSHOT_NOT_FOUND_CODES:
                    raise
    return {"snapshots_deleted": deleted}


def _run_terraform_teardown(ctx: _NukeContext) -> dict:
    if not ctx.mock:
        try:
            _delete_app_security_group(ctx, str(ctx.infra.id))
        except PolicyRefreshRequiredForNuke:
            raise
        except Exception as e:
            logger.warning(f"Nuke: pre-destroy app SG delete failed for {ctx.infra.id} (non-fatal): {e}")

    TerraformWorker.destroy(str(ctx.infra.id), nuke=True)
    env = Environment.objects.filter(infrastructure_id=ctx.infra.id).first()
    if env is None:
        return {"status": "DESTROYED"}
    if env.status != "DESTROYED":
        raise RuntimeError(env.error_message or f"terraform destroy left environment in {env.status}")
    return {"status": "DESTROYED"}


def _cleanup_out_of_terraform_leftovers(ctx: _NukeContext) -> dict:
    if ctx.mock:
        return {"mock": True}

    infra_id = str(ctx.infra.id)
    detail = {"codebuild": _delete_codebuild_resources(ctx, infra_id)}
    detail["app_security_group"] = _delete_app_security_group(ctx, infra_id)
    detail["app_log_groups"] = _delete_app_log_groups(ctx)
    detail["cluster_log_groups"] = _delete_cluster_log_groups(ctx)
    detail["database_snapshots"] = _cleanup_database_snapshots(ctx)
    detail["task_definitions"] = _delete_tagged_task_definitions(ctx)
    return detail


def _delete_app_security_group(ctx: _NukeContext, infra_id: str) -> dict:
    sg_name = app_security_group_name(infra_id)
    ec2 = ctx.boto_client("ec2")
    try:
        found = ec2.describe_security_groups(
            Filters=[{"Name": "group-name", "Values": [sg_name]}]
        )["SecurityGroups"]
    except ClientError as e:
        _raise_if_access_denied(e)
        raise
    if not found:
        return {"name": sg_name, "deleted": False, "reason": "not found"}
    sg_id = found[0]["GroupId"]
    try:
        ec2.delete_security_group(GroupId=sg_id)
        return {"name": sg_name, "id": sg_id, "deleted": True}
    except ClientError as e:
        _raise_if_access_denied(e)
        code = e.response.get("Error", {}).get("Code", "")
        if code == "InvalidGroup.NotFound":
            return {"name": sg_name, "deleted": False, "reason": "not found"}
        raise


def _verify_nothing_left(ctx: _NukeContext) -> dict:
    if ctx.mock:
        ctx.run.leftovers = []
        return {"mock": True}

    infra_id = str(ctx.infra.id)
    leftovers = []
    leftovers.extend(_tagged_leftovers(ctx, infra_id))
    if ctx.region != GLOBAL_EDGE_REGION:
        leftovers.extend(_tagged_leftovers(ctx, infra_id, region=GLOBAL_EDGE_REGION))
    leftovers.extend(_custom_domain_leftovers(ctx))
    leftovers.extend(_untagged_leftovers(ctx, infra_id))

    ctx.run.leftovers = leftovers
    return {"leftovers_found": len(leftovers)}


# CloudFront distributions (global) and the certificates they use are listed in us-east-1.
GLOBAL_EDGE_REGION = "us-east-1"


def _custom_domain_leftovers(ctx: _NukeContext) -> list:
    from api.models.custom_domain import CustomDomain

    return [
        {"type": "custom_domain", "id": d.hostname,
         "reason": f"custom domain still {d.status.lower()} (distribution, certificate or zone records may remain)"}
        for d in CustomDomain.objects.filter(infrastructure=ctx.infra).exclude(status='DISABLED')
    ]


def _tagged_leftovers(ctx: _NukeContext, infra_id: str, region: str | None = None) -> list:
    tagging = ctx.boto_client("resourcegroupstaggingapi", region=region)
    leftovers = []
    try:
        paginator = tagging.get_paginator("get_resources")
        for page in paginator.paginate(TagFilters=[{"Key": TAG_INFRA_KEY, "Values": [infra_id]}]):
            for resource in page.get("ResourceTagMappingList", []):
                arn = resource["ResourceARN"]
                if _is_deleted_tombstone(ctx, arn):
                    continue
                leftovers.append({"type": arn.split(":")[2] if ":" in arn else "unknown", "id": arn,
                                   "reason": f"still tagged {TAG_INFRA_KEY}={infra_id}"})
    except ClientError as e:
        _raise_if_access_denied(e)
        raise
    return leftovers


def _own_state_leftovers(ctx: _NukeContext) -> list:
    bucket, table, prefix = _state_names(ctx)
    leftovers = []
    try:
        page = ctx.boto_client("s3").list_object_versions(Bucket=bucket, Prefix=prefix, MaxKeys=1)
        if page.get("Versions") or page.get("DeleteMarkers"):
            leftovers.append({"type": "terraform_state", "id": f"s3://{bucket}/{prefix}", "reason": "still present"})
    except ClientError as e:
        _raise_if_access_denied(e)
        if e.response.get("Error", {}).get("Code") not in ("NoSuchBucket", "404"):
            raise
    dynamodb = ctx.boto_client("dynamodb")
    for lock_id in _own_lock_ids(bucket, prefix):
        try:
            if dynamodb.get_item(TableName=table, Key={"LockID": {"S": lock_id}}).get("Item"):
                leftovers.append({"type": "terraform_lock", "id": lock_id, "reason": "still present"})
        except ClientError as e:
            _raise_if_access_denied(e)
            if e.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                raise
    return leftovers


_EC2_DESCRIBE_BY_ID = {
    "subnet": ("describe_subnets", "SubnetIds", "Subnets"),
    "vpc": ("describe_vpcs", "VpcIds", "Vpcs"),
    "security-group": ("describe_security_groups", "GroupIds", "SecurityGroups"),
    "route-table": ("describe_route_tables", "RouteTableIds", "RouteTables"),
    "internet-gateway": ("describe_internet_gateways", "InternetGatewayIds", "InternetGateways"),
    "network-acl": ("describe_network_acls", "NetworkAclIds", "NetworkAcls"),
    "network-interface": ("describe_network_interfaces", "NetworkInterfaceIds", "NetworkInterfaces"),
    "elastic-ip": ("describe_addresses", "AllocationIds", "Addresses"),
    "vpc-endpoint": ("describe_vpc_endpoints", "VpcEndpointIds", "VpcEndpoints"),
}


_ECS_GONE_CODES = ("ClusterNotFoundException", "ServiceNotFoundException")


def _is_deleted_tombstone(ctx: _NukeContext, arn: str) -> bool:
    resource = arn.split(":", 5)[-1]
    kind, _, resource_id = resource.partition("/")
    ec2 = None
    try:
        if kind == "natgateway":
            ec2 = ctx.boto_client("ec2")
            gateways = ec2.describe_nat_gateways(NatGatewayIds=[resource_id])["NatGateways"]
            return not gateways or gateways[0]["State"] == "deleted"
        if kind in ("cluster", "task-definition") and arn.split(":")[2] == "ecs":
            ecs = ctx.boto_client("ecs")
            if kind == "cluster":
                clusters = ecs.describe_clusters(clusters=[arn])["clusters"]
                return not clusters or clusters[0]["status"] == "INACTIVE"
            definition = ecs.describe_task_definition(taskDefinition=arn)["taskDefinition"]
            return definition["status"] == "DELETE_IN_PROGRESS"
        if kind in ("service", "task") and arn.split(":")[2] == "ecs":
            cluster = resource_id.split("/", 1)[0]
            ecs = ctx.boto_client("ecs")
            if kind == "service":
                services = ecs.describe_services(cluster=cluster, services=[arn])["services"]
                return not services or services[0]["status"] == "INACTIVE"
            tasks = ecs.describe_tasks(cluster=cluster, tasks=[arn])["tasks"]
            return not tasks or tasks[0]["lastStatus"] == "STOPPED"
        if kind == "instance":
            ec2 = ctx.boto_client("ec2")
            reservations = ec2.describe_instances(InstanceIds=[resource_id])["Reservations"]
            states = [i["State"]["Name"] for r in reservations for i in r["Instances"]]
            return not states or all(state == "terminated" for state in states)
        if arn.split(":")[2] == "ec2" and kind in _EC2_DESCRIBE_BY_ID:
            method, id_param, result_key = _EC2_DESCRIBE_BY_ID[kind]
            ec2 = ctx.boto_client("ec2")
            return not getattr(ec2, method)(**{id_param: [resource_id]})[result_key]
    except ClientError as e:
        _raise_if_access_denied(e)
        code = e.response.get("Error", {}).get("Code", "")
        return code.endswith(".NotFound") or code in _ECS_GONE_CODES
    return False


def _untagged_leftovers(ctx: _NukeContext, infra_id: str) -> list:
    leftovers = []

    project_name = _codebuild_project_name(infra_id)
    codebuild = ctx.boto_client("codebuild")
    projects = codebuild.batch_get_projects(names=[project_name])["projects"]
    if projects:
        leftovers.append({"type": "codebuild_project", "id": project_name, "reason": "still present"})

    role_name = _codebuild_role_name(infra_id)
    iam = ctx.boto_client("iam")
    if _iam_role_exists(iam, role_name):
        leftovers.append({"type": "iam_role", "id": role_name, "reason": "still present"})

    leftovers.extend(_own_state_leftovers(ctx))

    logs = ctx.boto_client("logs")
    for name in _cluster_log_group_names(ctx):
        groups = logs.describe_log_groups(logGroupNamePrefix=name)["logGroups"]
        if any(group["logGroupName"] == name for group in groups):
            leftovers.append({"type": "log_group", "id": name, "reason": "still present"})

    for db in Database.objects.filter(environment__infrastructure_id=infra_id):
        if db.engine == "redis" or not db.final_snapshot_id:
            continue
        if _snapshot_exists(ctx, db):
            leftovers.append({"type": "db_snapshot", "id": db.final_snapshot_id, "reason": "still present"})

    return leftovers


def _iam_role_exists(iam, role_name: str) -> bool:
    try:
        iam.get_role(RoleName=role_name)
        return True
    except ClientError as e:
        _raise_if_access_denied(e)
        if e.response.get("Error", {}).get("Code") == "NoSuchEntity":
            return False
        raise


def _snapshot_exists(ctx: _NukeContext, db: Database) -> bool:
    rds = ctx.boto_client("rds")
    try:
        if db.engine == "docdb":
            rds.describe_db_cluster_snapshots(DBClusterSnapshotIdentifier=db.final_snapshot_id)
        else:
            rds.describe_db_snapshots(DBSnapshotIdentifier=db.final_snapshot_id)
        return True
    except ClientError as e:
        _raise_if_access_denied(e)
        if e.response.get("Error", {}).get("Code") in _SNAPSHOT_NOT_FOUND_CODES:
            return False
        raise
