"""Read-only scan of one infrastructure's footprint in its AWS account. inventory() and verify()
are both this scan, run before and after the teardown. Nothing here mutates."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from api.cloud_providers.aws.teardown import catalog
from api.cloud_providers.teardown import Resource
from api.common.naming import environment_name
from api.models.database import Database
from api.services.nuke_errors import (
    PolicyRefreshRequiredForNuke,
    _raise_if_access_denied,
    is_access_denied,
)
from api.services.nuke_leftovers import (
    _cluster_log_group_names,
    _codebuild_project_name,
    _codebuild_role_name,
)
from api.services.nuke_state_backend import _own_lock_ids, _state_names
from botocore.exceptions import ClientError
from shared.aws.cost_tags import TAG_INFRA_KEY

if TYPE_CHECKING:
    from api.cloud_providers.aws.teardown.nuke import _NukeContext

# CloudFront distributions (global) and the certificates they use are listed in us-east-1.
GLOBAL_EDGE_REGION = "us-east-1"
DEPLOYMENT_ROLE = "LaunchpadDeploymentRole"
DEPLOYMENT_POLICY = "LaunchpadDeploymentPolicy"
SNAPSHOT_KINDS = ("rds:snapshot", "rds:cluster-snapshot", "elasticache:snapshot")
_SNAPSHOT_NOT_FOUND_CODES = {"DBSnapshotNotFound", "DBSnapshotNotFoundFault", "DBClusterSnapshotNotFoundFault"}


def resource_for(arn: str, *, owner: str, status: str = "present", reason: str = "", location: str = "") -> Resource:
    kind = catalog.describe(arn)
    retained_free = status == "retained" and kind.kind not in SNAPSHOT_KINDS
    return Resource(
        kind=kind.kind, id=arn, name=catalog.arn_path(arn)[1][-1] if catalog.arn_path(arn)[1] else arn,
        location=location or catalog.arn_region(arn), billable=kind.billable and not retained_free,
        usd_per_day=0.0 if retained_free else kind.usd_per_day, owner=owner, status=status, reason=reason,
        manual_commands=() if status == "deleted" else (catalog.manual_command(kind, arn),),
    )


class Scan:
    def __init__(self, ctx: _NukeContext, retain_snapshots: bool = False):
        self.ctx = ctx
        self.retain_snapshots = retain_snapshots
        self.infra_id = str(ctx.infra.id)
        self.leftovers: list[Resource] = []
        self.checked: list[str] = []
        self.unchecked: list[str] = []
        # scope -> plain-language reason and the command the customer can run instead
        self.unchecked_reasons: dict[str, str] = {}
        self.unchecked_commands: dict[str, str] = {}

    def note_unchecked(self, scope: str, error: Exception, check_yourself: str) -> None:
        """A read that failed never aborts the run: the scope is reported as unchecked, with why and
        how the customer can check it, and the remaining scopes still run."""
        if scope not in self.unchecked:
            self.unchecked.append(scope)
        self.unchecked_reasons[scope] = unchecked_reason(scope, error, check_yourself)
        self.unchecked_commands[scope] = check_yourself

    def regions(self) -> list[str]:
        return list(dict.fromkeys([self.ctx.region, GLOBAL_EDGE_REGION]))

    def tagged_arns(self, region: str) -> list[str]:
        home = region == self.ctx.region
        tagging = self.ctx.boto_client("resourcegroupstaggingapi", region=None if home else region)
        arns = []
        for page in tagging.get_paginator("get_resources").paginate(
            TagFilters=[{"Key": TAG_INFRA_KEY, "Values": [self.infra_id]}],
        ):
            arns.extend(r["ResourceARN"] for r in page.get("ResourceTagMappingList", []))
        client_for = (lambda service: self.ctx.boto_client(service, region=None if home else region))
        # Probes outside the tagging index are each best effort: a denied one (an organization SCP
        # denied ec2:DescribeAddresses on a real account) marks its scope unchecked instead of
        # aborting the run, and the indexed resources are still swept and verified.
        extra = []
        try:
            extra.extend(elastic_ips_outside_the_index(client_for, region, self.ctx.account_id, self.infra_id))
        except ClientError as e:
            self.note_unchecked(f"{region}: Elastic IPs", e,
                                f"aws ec2 describe-addresses --region {region} --filters "
                                f"Name=tag:{TAG_INFRA_KEY},Values={self.infra_id}")
        if home:
            try:
                extra.extend(tagged_workload_roles(client_for, self.ctx.account_id, self.infra_id))
            except ClientError as e:
                self.note_unchecked("global: IAM roles", e,
                                    f"aws iam list-roles --query \"Roles[?starts_with(RoleName, '{environment_name(self.infra_id)}')"
                                    f" || starts_with(RoleName, 'launchpad-codebuild-role-{self.infra_id}')].RoleName\"")
        return list(dict.fromkeys([*arns, *extra]))

    def run(self, *, include_access: bool = False) -> Scan:
        for region in self.regions():
            try:
                self._tagged(region)
                self.checked.append(region)
            except (ClientError, PolicyRefreshRequiredForNuke) as e:
                self.note_unchecked(f"{region}: tagged resources", e,
                                    f"aws resourcegroupstaggingapi get-resources --region {region} "
                                    f"--tag-filters Key={TAG_INFRA_KEY},Values={self.infra_id}")
        try:
            self._untagged()
            self.checked.append("untagged")
        except (ClientError, PolicyRefreshRequiredForNuke) as e:
            self.note_unchecked("untagged: CodeBuild, log groups, database snapshots, Terraform state", e,
                                f"bash verify_cleanup.sh --infra-id {self.infra_id} --regions {self.ctx.region}")
        self._custom_domains()
        if include_access:
            self._access()
        return self

    def _tagged(self, region: str) -> None:
        from api.cloud_providers.aws.teardown.nuke import _is_deleted_tombstone

        for arn in self.tagged_arns(region):
            state = self._scheduled_state(arn)
            if state == "gone" or _is_deleted_tombstone(self.ctx, arn):
                continue
            kind = catalog.describe(arn).kind
            if state == "scheduled":
                self.leftovers.append(resource_for(
                    arn, owner="terraform", status="retained", location=region,
                    reason="scheduled for deletion by AWS; free until then",
                ))
            elif kind in SNAPSHOT_KINDS and self.retain_snapshots:
                self.leftovers.append(resource_for(
                    arn, owner="terraform", status="retained", location=region, reason="kept: you chose to keep snapshots",
                ))
            else:
                self.leftovers.append(resource_for(
                    arn, owner="terraform", location=region, reason=f"still tagged {TAG_INFRA_KEY}={self.infra_id}",
                ))

    def _scheduled_state(self, arn: str) -> str:
        kind = catalog.describe(arn).kind
        try:
            if kind == "kms:key":
                state = self.ctx.boto_client("kms", region=catalog.arn_region(arn)).describe_key(
                    KeyId=catalog.arn_path(arn)[1][0])["KeyMetadata"]["KeyState"]
                return "scheduled" if state in ("PendingDeletion", "PendingReplicaDeletion") else "present"
            if kind == "secretsmanager:secret":
                secret = self.ctx.boto_client("secretsmanager", region=catalog.arn_region(arn)).describe_secret(SecretId=arn)
                return "scheduled" if secret.get("DeletedDate") else "present"
        except ClientError as e:
            _raise_if_access_denied(e)
            code = e.response.get("Error", {}).get("Code", "")
            if code in ("NotFoundException", "ResourceNotFoundException"):
                return "gone"
            raise
        return "present"

    def _untagged(self) -> None:
        ctx, infra_id = self.ctx, self.infra_id
        region = ctx.region
        arn_prefix = f"arn:aws:%s:{region}:{ctx.account_id}"

        project = _codebuild_project_name(infra_id)
        if ctx.boto_client("codebuild").batch_get_projects(names=[project])["projects"]:
            self.leftovers.append(resource_for(f"{arn_prefix % 'codebuild'}:project/{project}", owner="sweep",
                                               reason="CodeBuild project outside Terraform"))
        role = _codebuild_role_name(infra_id)
        if _iam_role_exists(ctx.boto_client("iam"), role):
            self.leftovers.append(resource_for(f"arn:aws:iam::{ctx.account_id}:role/{role}", owner="sweep",
                                               reason="CodeBuild role outside Terraform"))

        logs = ctx.boto_client("logs")
        names = [*_cluster_log_group_names(ctx), f"/aws/codebuild/{project}"]
        apps_detail = ((ctx.run.step("apps") or {}).get("detail") if ctx.run else None) or {}
        names.extend(apps_detail.get("log_groups") or [] if isinstance(apps_detail, dict) else [])
        for name in dict.fromkeys(names):
            groups = logs.describe_log_groups(logGroupNamePrefix=name)["logGroups"]
            if any(group["logGroupName"] == name for group in groups):
                self.leftovers.append(resource_for(f"{arn_prefix % 'logs'}:log-group:{name}", owner="sweep",
                                                   reason="log group AWS created for this infrastructure"))

        for db in Database.objects.filter(environment__infrastructure_id=infra_id):
            if db.engine == "redis" or not db.final_snapshot_id:
                continue
            kind = "cluster-snapshot" if db.engine == "docdb" else "snapshot"
            if _snapshot_exists(ctx, db):
                arn = f"{arn_prefix % 'rds'}:{kind}:{db.final_snapshot_id}"
                if self.retain_snapshots:
                    self.leftovers.append(resource_for(arn, owner="sweep", status="retained",
                                                       reason="kept: you chose to keep snapshots"))
                else:
                    self.leftovers.append(resource_for(arn, owner="sweep", reason="final database snapshot"))

        self._own_state()

    def _own_state(self) -> None:
        ctx = self.ctx
        bucket, table, prefix = _state_names(ctx)
        try:
            page = ctx.boto_client("s3").list_object_versions(Bucket=bucket, Prefix=prefix, MaxKeys=1)
            if page.get("Versions") or page.get("DeleteMarkers"):
                self.leftovers.append(Resource(
                    kind="terraform_state", id=f"s3://{bucket}/{prefix}", location=ctx.region, billable=False,
                    usd_per_day=0.0, owner="data", reason="Terraform state for this infrastructure",
                    manual_commands=(f"aws s3 rm s3://{bucket}/{prefix} --recursive",),
                ))
        except ClientError as e:
            _raise_if_access_denied(e)
            if e.response.get("Error", {}).get("Code") not in ("NoSuchBucket", "404"):
                raise
        dynamodb = ctx.boto_client("dynamodb")
        for lock_id in _own_lock_ids(bucket, prefix):
            try:
                if dynamodb.get_item(TableName=table, Key={"LockID": {"S": lock_id}}).get("Item"):
                    self.leftovers.append(Resource(
                        kind="terraform_lock", id=lock_id, location=ctx.region, billable=False, usd_per_day=0.0,
                        owner="data", reason="Terraform lock row for this infrastructure",
                        manual_commands=((f"aws dynamodb delete-item --region {ctx.region} --table-name {table} "
                                          f"--key '{{\"LockID\": {{\"S\": \"{lock_id}\"}}}}'"),),
                    ))
            except ClientError as e:
                _raise_if_access_denied(e)
                if e.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                    raise

    def _custom_domains(self) -> None:
        from api.models.custom_domain import CustomDomain

        for domain in CustomDomain.objects.filter(infrastructure=self.ctx.infra).exclude(status="DISABLED"):
            self.leftovers.append(Resource(
                kind="custom_domain", id=domain.hostname, location="global", billable=True, usd_per_day=0.0,
                owner="sweep", reason=f"custom domain still {domain.status.lower()} (distribution, certificate "
                "or zone records may remain)",
                manual_commands=(f"bash verify_cleanup.sh --infra-id {self.infra_id} --hostnames {domain.hostname}",),
            ))

    def _access(self) -> None:
        ctx = self.ctx
        account = ctx.account_id
        if _iam_role_exists(ctx.boto_client("iam"), DEPLOYMENT_ROLE):
            self.leftovers.append(Resource(
                kind="iam:role", id=f"arn:aws:iam::{account}:role/{DEPLOYMENT_ROLE}", name=DEPLOYMENT_ROLE,
                location="global", billable=False, usd_per_day=0.0, owner="access",
                reason="Launchpad's access to this account (removed last, once nothing else is left)",
                manual_commands=("LAUNCHPAD_REMOVE_ALL=1 bash delete_aws_role.sh",),
            ))


def unchecked_reason(scope: str, error: Exception, check_yourself: str) -> str:
    """Plain language for a scope a read could not cover, with the one command that checks it."""
    denied = isinstance(error, PolicyRefreshRequiredForNuke) or (isinstance(error, ClientError) and is_access_denied(error))
    message = str(error.response.get("Error", {}).get("Message", "")) if isinstance(error, ClientError) else str(error)
    action = re.search(r"perform: ([A-Za-z0-9-]+:[A-Za-z0-9]+)", message)
    if denied:
        what = action.group(1) if action else "the read it needs"
        return (f"AWS denied {what} to LaunchpadDeploymentRole, so {scope} could not be checked. If this "
                "infrastructure's policy is behind, run the Refresh policy command and retry; if your organization's "
                f"service control policy blocks the call, check it yourself: {check_yourself}")
    code = error.response.get("Error", {}).get("Code", "error") if isinstance(error, ClientError) else type(error).__name__
    return f"{scope} could not be checked ({code}). Retry, or check it yourself: {check_yourself}"


def tagged_outside_the_tagging_index(client_for, region: str, account: str, infra_id: str, *,
                                     global_pass: bool) -> list[str]:
    """Tagged resources the Resource Groups Tagging API can miss: Elastic IPs (Floci leaves them out
    of its index) and IAM roles (global; asked once, on the home-region pass). Found through the
    owning service's own tag filter or tags."""
    arns = elastic_ips_outside_the_index(client_for, region, account, infra_id)
    if not global_pass:
        return arns
    return [*arns, *tagged_workload_roles(client_for, account, infra_id)]


def elastic_ips_outside_the_index(client_for, region: str, account: str, infra_id: str) -> list[str]:
    return [
        f"arn:aws:ec2:{region}:{account}:elastic-ip/{address['AllocationId']}"
        for address in client_for("ec2").describe_addresses(
            Filters=[{"Name": f"tag:{TAG_INFRA_KEY}", "Values": [infra_id]}],
        ).get("Addresses", [])
        if address.get("AllocationId")
    ]


def tagged_workload_roles(client_for, account: str, infra_id: str) -> list[str]:
    arns = []
    iam = client_for("iam")
    prefixes = (environment_name(infra_id), f"launchpad-codebuild-role-{infra_id}")
    for page in iam.get_paginator("list_roles").paginate():
        for role in page.get("Roles", []):
            name = role.get("RoleName", "")
            if not name.startswith(prefixes):
                continue
            tags = {t["Key"]: t["Value"] for t in iam.list_role_tags(RoleName=name).get("Tags", [])}
            if tags.get(TAG_INFRA_KEY) == infra_id:
                arns.append(role.get("Arn") or f"arn:aws:iam::{account}:role/{name}")
    return arns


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
