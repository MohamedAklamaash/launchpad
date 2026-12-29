"""The AWS Nuke: the step context and every step the worker runs for an AWS infrastructure.

Moved out of api/services/nuke_worker.py so provider specifics live with the provider
(docs/ADDING_A_PROVIDER.md); nuke_worker re-exports these names."""
import logging
import time
from typing import ClassVar

import boto3
from api.cloud_providers.aws.authenticate import authenticate_infrastructure
from api.cloud_providers.aws.teardown.scan import Scan
from api.cloud_providers.aws.teardown.sweeper import Sweeper
from api.cloud_providers.teardown import TeardownOptions
from api.common.envs.application import app_config
from api.models.database import Database
from api.models.environment import Environment
from api.models.infrastructure import Infrastructure
from api.models.nuke_run import NukeRun
from api.services.cfn_onboarding import CFN_STACK_REGION
from api.services.nuke_deployment_role import _manage_deployment_role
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
from api.services.terraform_worker import TerraformWorker
from botocore.exceptions import ClientError
from django.conf import settings
from shared.aws.app_security_group import app_security_group_name
from shared.aws.cost_tags import TAG_INFRA_KEY
from shared.mode import is_dev_mode
from shared.resilience.http_client import ResilientHttpClient

logger = logging.getLogger(__name__)

_SNAPSHOT_NOT_FOUND_CODES = {"DBSnapshotNotFound", "DBSnapshotNotFoundFault", "DBClusterSnapshotNotFoundFault"}


class _NukeContext:
    def __init__(self, infra: Infrastructure, run: NukeRun, options: TeardownOptions | None = None):
        self.infra = infra
        self.run = run
        self.options = options or TeardownOptions()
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

    def step_sweep(self) -> dict:
        return _sweep_tagged_strays(self)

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
        ("sweep", lambda ctx: ctx.step_sweep(), False),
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
    if ctx.options.retain_snapshots:
        return {"snapshots_deleted": [], "retained": [db.final_snapshot_id for db in rows if db.final_snapshot_id]}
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

    TerraformWorker.destroy(str(ctx.infra.id), nuke=True, retain_snapshots=ctx.options.retain_snapshots)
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

    scan = Scan(ctx, retain_snapshots=ctx.options.retain_snapshots).run()
    blocking = [r for r in scan.leftovers if r.status != "retained"]
    retained = [r for r in scan.leftovers if r.status == "retained"]
    ctx.run.leftovers = [r.to_dict() for r in blocking] + [_unchecked_entry(scan, scope) for scope in scan.unchecked]
    return {
        "leftovers_found": len(ctx.run.leftovers),
        "retained": [r.to_dict() for r in retained],
        "checked": scan.checked,
        "usd_per_day_left": round(sum(r.usd_per_day or 0.0 for r in blocking), 3),
    }


def _unchecked_entry(scan: Scan, scope: str) -> dict:
    return {
        "type": "unchecked", "kind": "unchecked", "id": scope, "name": scope, "status": "manual", "owner": "sweep",
        "billable": False, "usd_per_day": None,
        "reason": scan.unchecked_reasons.get(scope, "could not be checked, so nothing-left cannot be claimed"),
        "manual_commands": [scan.unchecked_commands[scope]] if scope in scan.unchecked_commands else [],
    }


def _sweep_tagged_strays(ctx: _NukeContext) -> dict:
    """Anything still tagged with this infrastructure after Terraform destroy: strays from lost
    state or half-applied runs. Pending or failed ones are reported by the verify step. A region
    whose listing is denied is reported unchecked (the verify step says so to the customer) and the
    run goes on to the state backend, verify and the deployment role."""
    if ctx.mock:
        return {"mock": True}
    scan = Scan(ctx)
    arns = []
    for region in scan.regions():
        try:
            arns.extend(scan.tagged_arns(region))
        except (ClientError, PolicyRefreshRequiredForNuke) as e:
            scan.note_unchecked(f"{region}: tagged resources", e,
                                f"aws resourcegroupstaggingapi get-resources --region {region} "
                                f"--tag-filters Key={TAG_INFRA_KEY},Values={ctx.infra.id}")
    unchecked = [_unchecked_entry(scan, scope) for scope in scan.unchecked]
    if not arns:
        return {"found": 0, "unchecked": unchecked}

    def client_for(service, region):
        return ctx.boto_client(service, region=region)

    result = Sweeper(client_for, retain_snapshots=ctx.options.retain_snapshots).sweep(arns)
    return {"found": len(arns), "deleted": result.deleted, "skipped": result.skipped,
            "pending": result.pending, "failed": result.failed, "unchecked": unchecked}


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
# An instance that is shutting down is already gone for the purposes of "is anything left": the tag index
# and its volumes lag the termination by minutes.
_INSTANCE_GONE_STATES = ("terminated", "shutting-down")


def _volume_is_going(ec2, volume: dict) -> bool:
    """Deleting or deleted, or attached only to instances that are going away with DeleteOnTermination."""
    if volume.get("State") in ("deleting", "deleted"):
        return True
    attachments = volume.get("Attachments") or []
    if not attachments or not all(a.get("DeleteOnTermination") for a in attachments):
        return False
    ids = [a["InstanceId"] for a in attachments]
    states = [i["State"]["Name"] for r in ec2.describe_instances(InstanceIds=ids)["Reservations"] for i in r["Instances"]]
    return bool(states) and all(state in _INSTANCE_GONE_STATES for state in states)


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
            return not states or all(state in _INSTANCE_GONE_STATES for state in states)
        if kind == "volume":
            ec2 = ctx.boto_client("ec2")
            volumes = ec2.describe_volumes(VolumeIds=[resource_id])["Volumes"]
            return all(_volume_is_going(ec2, volume) for volume in volumes)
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
