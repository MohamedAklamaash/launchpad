"""Deletes whatever is still tagged launchpad:infra=<id> after Terraform destroy: strays from lost
state, half-applied runs, and things AWS services created on our behalf with our tags.

Deletes in catalog sweep_order (dependents first). A resource that cannot go yet (a NAT gateway
still deleting, a security group an ENI still uses) is retried on the next pass; between passes
the sweeper waits. A resource is skipped when it is shared state (the Terraform state bucket and
lock table) or Launchpad's own access (revoke_access removes those)."""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from api.cloud_providers.aws.teardown import catalog
from api.services.nuke_errors import _raise_if_access_denied
from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)

GLOBAL_CLIENT_REGION = "us-east-1"
PASS_WAIT_SECONDS = 20
SWEEP_TIMEOUT_SECONDS = 20 * 60

_GONE_CODES = (
    "NotFound", "NoSuchEntity", "NoSuchBucket", "ResourceNotFoundException", "ClusterNotFoundException",
    "ServiceNotFoundException", "NoSuchDistribution", "RepositoryNotFoundException", "LoadBalancerNotFound",
    "TargetGroupNotFound", "ListenerNotFound", "DBInstanceNotFound", "DBClusterNotFoundFault",
    "DBSnapshotNotFound", "DBClusterSnapshotNotFoundFault", "DBSubnetGroupNotFoundFault",
    "DBParameterGroupNotFound", "DBClusterParameterGroupNotFound", "CacheClusterNotFound",
    "ReplicationGroupNotFoundFault", "SnapshotNotFoundFault", "CacheSubnetGroupNotFoundFault",
    "InvalidAllocationID.NotFound",
)
_WAIT_CODES = (
    "DependencyViolation", "ResourceInUse", "ResourceInUseException", "InvalidDBInstanceState",
    "InvalidDBClusterStateFault", "InvalidDBSubnetGroupStateFault", "InvalidReplicationGroupState",
    "InvalidCacheClusterState", "ClusterContainsServicesException", "ClusterContainsTasksException",
    "DistributionNotDisabled", "PreconditionFailed", "VolumeInUse", "InvalidIPAddress.InUse",
    "InvalidNetworkInterface.InUse", "InvalidState", "ConflictException", "OperationAborted",
)


class StillDraining(Exception):
    """Deletion started or blocked by a dependent that is going away: try again next pass."""


def _is_gone(code: str) -> bool:
    return code in _GONE_CODES or code.endswith("NotFound")


def _protected_name(arn: str) -> bool:
    _, path = catalog.arn_path(arn)
    name = path[0] if path else ""
    return name.startswith(("launchpad-tf-state-", "launchpad-tf-locks-")) or name in (
        "LaunchpadDeploymentRole", "LaunchpadDeploymentPolicy",
    ) or ":oidc-provider/" in arn


@dataclass
class SweepResult:
    deleted: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    pending: list = field(default_factory=list)
    failed: list = field(default_factory=list)


class Sweeper:
    def __init__(self, client_for: Callable[[str, str | None], object], *, retain_snapshots: bool = False,
                 sleep=time.sleep, monotonic=time.monotonic, timeout_seconds: int = SWEEP_TIMEOUT_SECONDS,
                 emit: Callable[[str, str, str], None] = lambda arn, status, reason: None):
        self._client_for = client_for
        self.retain_snapshots = retain_snapshots
        self._sleep = sleep
        self._monotonic = monotonic
        self.timeout_seconds = timeout_seconds
        self._emit = emit

    def client(self, service: str, arn: str):
        region = catalog.arn_region(arn)
        return self._client_for(service, GLOBAL_CLIENT_REGION if region == "global" else region)

    def sweep(self, arns: list[str]) -> SweepResult:
        result = SweepResult()
        todo = []
        for arn in dict.fromkeys(arns):
            kind = catalog.describe(arn)
            if _protected_name(arn) or kind.kind in ("route53:hostedzone", "iam:oidc-provider"):
                result.skipped.append({"arn": arn, "reason": "shared state or Launchpad's access"})
            elif self.retain_snapshots and kind.kind in ("rds:snapshot", "rds:cluster-snapshot", "elasticache:snapshot"):
                result.skipped.append({"arn": arn, "reason": "snapshot kept (retain_snapshots)"})
            elif kind.kind == "unknown":
                result.failed.append({"arn": arn, "reason": "unknown kind; delete it by hand"})
            else:
                todo.append((kind.sweep_order, arn, kind.kind))
        todo.sort()

        deadline = self._monotonic() + self.timeout_seconds
        while todo:
            waiting = []
            for order, arn, kind in todo:
                try:
                    self._delete(kind, arn)
                    result.deleted.append(arn)
                    self._emit(arn, "deleted", "")
                except StillDraining as e:
                    waiting.append((order, arn, kind, str(e)))
                except ClientError as e:
                    _raise_if_access_denied(e)
                    code = e.response.get("Error", {}).get("Code", "")
                    if _is_gone(code):
                        result.deleted.append(arn)
                        self._emit(arn, "deleted", "already gone")
                    elif code in _WAIT_CODES:
                        waiting.append((order, arn, kind, f"{code}: {e}"))
                    else:
                        result.failed.append({"arn": arn, "reason": f"{code}: {e}"})
                        self._emit(arn, "failed", code)
            todo = [(o, a, k) for o, a, k, _ in waiting]
            if not todo:
                break
            if self._monotonic() >= deadline:
                result.pending = [{"arn": a, "reason": r} for _, a, _, r in waiting]
                break
            logger.info("sweep: %d resource(s) still draining; next pass in %ss", len(todo), PASS_WAIT_SECONDS)
            self._sleep(PASS_WAIT_SECONDS)
        return result

    def _delete(self, kind: str, arn: str) -> None:
        handler = getattr(self, "_delete_" + kind.replace(":", "_").replace("-", "_"), None)
        if handler is None:
            raise ClientError({"Error": {"Code": "Unsupported", "Message": f"no deleter for {kind}"}}, "Sweep")
        handler(arn)

    def _path(self, arn: str) -> list[str]:
        return catalog.arn_path(arn)[1]

    # ECS
    def _delete_ecs_service(self, arn):
        cluster, name = self._path(arn)[:2]
        ecs = self.client("ecs", arn)
        ecs.update_service(cluster=cluster, service=name, desiredCount=0)
        ecs.delete_service(cluster=cluster, service=name, force=True)

    def _delete_ecs_task(self, arn):
        cluster = self._path(arn)[0]
        self.client("ecs", arn).stop_task(cluster=cluster, task=arn, reason="Launchpad teardown")

    def _delete_ecs_task_definition(self, arn):
        ecs = self.client("ecs", arn)
        try:
            ecs.deregister_task_definition(taskDefinition=arn)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") not in ("ClientException", "InvalidParameterException"):
                raise
        ecs.delete_task_definitions(taskDefinitions=[arn])

    def _delete_ecs_cluster(self, arn):
        self.client("ecs", arn).delete_cluster(cluster=arn)

    # EKS
    def _delete_eks_nodegroup(self, arn):
        cluster, name = self._path(arn)[:2]
        eks = self.client("eks", arn)
        status = eks.describe_nodegroup(clusterName=cluster, nodegroupName=name)["nodegroup"]["status"]
        if status != "DELETING":
            eks.delete_nodegroup(clusterName=cluster, nodegroupName=name)
        raise StillDraining(f"node group {name} deleting")

    def _delete_eks_cluster(self, arn):
        name = self._path(arn)[0]
        eks = self.client("eks", arn)
        status = eks.describe_cluster(name=name)["cluster"]["status"]
        if status != "DELETING":
            eks.delete_cluster(name=name)
        raise StillDraining(f"cluster {name} deleting")

    # CloudFront and ACM
    def _delete_cloudfront_distribution(self, arn):
        dist_id = self._path(arn)[0]
        cloudfront = self.client("cloudfront", arn)
        current = cloudfront.get_distribution_config(Id=dist_id)
        config, etag = current["DistributionConfig"], current["ETag"]
        if config.get("Enabled"):
            config["Enabled"] = False
            cloudfront.update_distribution(Id=dist_id, IfMatch=etag, DistributionConfig=config)
            raise StillDraining(f"distribution {dist_id} disabling")
        status = cloudfront.get_distribution(Id=dist_id)["Distribution"]["Status"]
        if status != "Deployed":
            raise StillDraining(f"distribution {dist_id} still {status}")
        cloudfront.delete_distribution(Id=dist_id, IfMatch=etag)

    def _delete_acm_certificate(self, arn):
        self.client("acm", arn).delete_certificate(CertificateArn=arn)

    # Databases
    def _delete_rds_db(self, arn):
        name = self._path(arn)[0]
        rds = self.client("rds", arn)
        instance = rds.describe_db_instances(DBInstanceIdentifier=name)["DBInstances"][0]
        if instance["DBInstanceStatus"] == "deleting":
            raise StillDraining(f"database {name} deleting")
        if instance.get("DeletionProtection"):
            rds.modify_db_instance(DBInstanceIdentifier=name, DeletionProtection=False, ApplyImmediately=True)
        if instance.get("DBClusterIdentifier"):
            rds.delete_db_instance(DBInstanceIdentifier=name)
        else:
            rds.delete_db_instance(DBInstanceIdentifier=name, SkipFinalSnapshot=True, DeleteAutomatedBackups=True)
        raise StillDraining(f"database {name} deleting")

    def _delete_rds_cluster(self, arn):
        name = self._path(arn)[0]
        rds = self.client("rds", arn)
        cluster = rds.describe_db_clusters(DBClusterIdentifier=name)["DBClusters"][0]
        if cluster["Status"] == "deleting":
            raise StillDraining(f"cluster {name} deleting")
        if cluster.get("DBClusterMembers"):
            raise StillDraining(f"cluster {name} still has instances")
        if cluster.get("DeletionProtection"):
            rds.modify_db_cluster(DBClusterIdentifier=name, DeletionProtection=False, ApplyImmediately=True)
        rds.delete_db_cluster(DBClusterIdentifier=name, SkipFinalSnapshot=True)
        raise StillDraining(f"cluster {name} deleting")

    def _delete_rds_snapshot(self, arn):
        self.client("rds", arn).delete_db_snapshot(DBSnapshotIdentifier=self._path(arn)[0])

    def _delete_rds_cluster_snapshot(self, arn):
        self.client("rds", arn).delete_db_cluster_snapshot(DBClusterSnapshotIdentifier=self._path(arn)[0])

    def _delete_rds_subgrp(self, arn):
        self.client("rds", arn).delete_db_subnet_group(DBSubnetGroupName=self._path(arn)[0])

    def _delete_rds_pg(self, arn):
        self.client("rds", arn).delete_db_parameter_group(DBParameterGroupName=self._path(arn)[0])

    def _delete_rds_cluster_pg(self, arn):
        self.client("rds", arn).delete_db_cluster_parameter_group(DBClusterParameterGroupName=self._path(arn)[0])

    def _delete_elasticache_replicationgroup(self, arn):
        self.client("elasticache", arn).delete_replication_group(ReplicationGroupId=self._path(arn)[0])
        raise StillDraining("replication group deleting")

    def _delete_elasticache_cluster(self, arn):
        self.client("elasticache", arn).delete_cache_cluster(CacheClusterId=self._path(arn)[0])
        raise StillDraining("cache node deleting")

    def _delete_elasticache_snapshot(self, arn):
        self.client("elasticache", arn).delete_snapshot(SnapshotName=self._path(arn)[0])

    def _delete_elasticache_subnetgroup(self, arn):
        self.client("elasticache", arn).delete_cache_subnet_group(CacheSubnetGroupName=self._path(arn)[0])

    # Load balancing
    def _delete_elasticloadbalancing_listener(self, arn):
        self.client("elbv2", arn).delete_listener(ListenerArn=arn)

    def _delete_elasticloadbalancing_loadbalancer(self, arn):
        elbv2 = self.client("elbv2", arn)
        elbv2.modify_load_balancer_attributes(
            LoadBalancerArn=arn, Attributes=[{"Key": "deletion_protection.enabled", "Value": "false"}],
        )
        elbv2.delete_load_balancer(LoadBalancerArn=arn)

    def _delete_elasticloadbalancing_targetgroup(self, arn):
        self.client("elbv2", arn).delete_target_group(TargetGroupArn=arn)

    # EC2 and networking
    def _delete_ec2_instance(self, arn):
        instance_id = self._path(arn)[0]
        ec2 = self.client("ec2", arn)
        reservations = ec2.describe_instances(InstanceIds=[instance_id])["Reservations"]
        states = [i["State"]["Name"] for r in reservations for i in r["Instances"]]
        if not states or all(s == "terminated" for s in states):
            return
        ec2.terminate_instances(InstanceIds=[instance_id])
        raise StillDraining(f"instance {instance_id} terminating")

    def _delete_ec2_volume(self, arn):
        self.client("ec2", arn).delete_volume(VolumeId=self._path(arn)[0])

    def _delete_ec2_snapshot(self, arn):
        self.client("ec2", arn).delete_snapshot(SnapshotId=self._path(arn)[0])

    def _delete_ec2_natgateway(self, arn):
        nat_id = self._path(arn)[0]
        ec2 = self.client("ec2", arn)
        gateways = ec2.describe_nat_gateways(NatGatewayIds=[nat_id])["NatGateways"]
        if not gateways or gateways[0]["State"] == "deleted":
            return
        if gateways[0]["State"] != "deleting":
            ec2.delete_nat_gateway(NatGatewayId=nat_id)
        raise StillDraining(f"NAT gateway {nat_id} deleting")

    def _delete_ec2_vpc_endpoint(self, arn):
        self.client("ec2", arn).delete_vpc_endpoints(VpcEndpointIds=[self._path(arn)[0]])

    def _delete_ec2_elastic_ip(self, arn):
        allocation_id = self._path(arn)[0]
        ec2 = self.client("ec2", arn)
        addresses = ec2.describe_addresses(AllocationIds=[allocation_id])["Addresses"]
        if not addresses:
            return
        if addresses[0].get("AssociationId"):
            ec2.disassociate_address(AssociationId=addresses[0]["AssociationId"])
        ec2.release_address(AllocationId=allocation_id)

    def _delete_ec2_network_interface(self, arn):
        eni_id = self._path(arn)[0]
        ec2 = self.client("ec2", arn)
        interfaces = ec2.describe_network_interfaces(NetworkInterfaceIds=[eni_id])["NetworkInterfaces"]
        if not interfaces:
            return
        attachment = interfaces[0].get("Attachment") or {}
        if interfaces[0]["Status"] == "in-use" and attachment.get("AttachmentId"):
            if attachment.get("InstanceOwnerId") not in (None, interfaces[0].get("OwnerId")):
                raise StillDraining(f"ENI {eni_id} held by {interfaces[0].get('RequesterId') or 'an AWS service'}")
            ec2.detach_network_interface(AttachmentId=attachment["AttachmentId"], Force=True)
            raise StillDraining(f"ENI {eni_id} detaching")
        ec2.delete_network_interface(NetworkInterfaceId=eni_id)

    def _delete_ec2_security_group(self, arn):
        group_id = self._path(arn)[0]
        ec2 = self.client("ec2", arn)
        try:
            ec2.delete_security_group(GroupId=group_id)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "DependencyViolation":
                raise
            self._drop_rules(ec2, group_id)
            raise StillDraining(f"security group {group_id} still referenced") from e

    @staticmethod
    def _drop_rules(ec2, group_id):
        groups = ec2.describe_security_groups(GroupIds=[group_id])["SecurityGroups"]
        if not groups:
            return
        group = groups[0]
        if group.get("IpPermissions"):
            ec2.revoke_security_group_ingress(GroupId=group_id, IpPermissions=group["IpPermissions"])
        if group.get("IpPermissionsEgress"):
            ec2.revoke_security_group_egress(GroupId=group_id, IpPermissions=group["IpPermissionsEgress"])

    def _delete_ec2_route_table(self, arn):
        table_id = self._path(arn)[0]
        ec2 = self.client("ec2", arn)
        tables = ec2.describe_route_tables(RouteTableIds=[table_id])["RouteTables"]
        if not tables:
            return
        for association in tables[0].get("Associations", []):
            if association.get("Main"):
                return
            ec2.disassociate_route_table(AssociationId=association["RouteTableAssociationId"])
        ec2.delete_route_table(RouteTableId=table_id)

    def _delete_ec2_subnet(self, arn):
        subnet_id = self._path(arn)[0]
        ec2 = self.client("ec2", arn)
        leftover = ec2.describe_network_interfaces(
            Filters=[{"Name": "subnet-id", "Values": [subnet_id]}, {"Name": "status", "Values": ["available"]}],
        )["NetworkInterfaces"]
        for interface in leftover:
            ec2.delete_network_interface(NetworkInterfaceId=interface["NetworkInterfaceId"])
        ec2.delete_subnet(SubnetId=subnet_id)

    def _delete_ec2_internet_gateway(self, arn):
        gateway_id = self._path(arn)[0]
        ec2 = self.client("ec2", arn)
        gateways = ec2.describe_internet_gateways(InternetGatewayIds=[gateway_id])["InternetGateways"]
        for attachment in (gateways[0].get("Attachments", []) if gateways else []):
            ec2.detach_internet_gateway(InternetGatewayId=gateway_id, VpcId=attachment["VpcId"])
        ec2.delete_internet_gateway(InternetGatewayId=gateway_id)

    def _delete_ec2_network_acl(self, arn):
        acl_id = self._path(arn)[0]
        ec2 = self.client("ec2", arn)
        acls = ec2.describe_network_acls(NetworkAclIds=[acl_id])["NetworkAcls"]
        if acls and acls[0].get("IsDefault"):
            return
        ec2.delete_network_acl(NetworkAclId=acl_id)

    def _delete_ec2_vpc(self, arn):
        self.client("ec2", arn).delete_vpc(VpcId=self._path(arn)[0])

    def _delete_ec2_launch_template(self, arn):
        self.client("ec2", arn).delete_launch_template(LaunchTemplateId=self._path(arn)[0])

    def _delete_ec2_key_pair(self, arn):
        self.client("ec2", arn).delete_key_pair(KeyPairId=self._path(arn)[0])

    # Images, builds, storage, logs, secrets
    def _delete_ecr_repository(self, arn):
        self.client("ecr", arn).delete_repository(repositoryName="/".join(self._path(arn)), force=True)

    def _delete_codebuild_project(self, arn):
        self.client("codebuild", arn).delete_project(name=self._path(arn)[0])

    def _delete_s3_bucket(self, arn):
        bucket = self._path(arn)[0]
        s3 = self.client("s3", arn)
        paginator = s3.get_paginator("list_object_versions")
        for page in paginator.paginate(Bucket=bucket):
            objects = [{"Key": v["Key"], "VersionId": v["VersionId"]}
                       for v in page.get("Versions", []) + page.get("DeleteMarkers", [])]
            for start in range(0, len(objects), 1000):
                s3.delete_objects(Bucket=bucket, Delete={"Objects": objects[start:start + 1000], "Quiet": True})
        s3.delete_bucket(Bucket=bucket)

    def _delete_logs_log_group(self, arn):
        self.client("logs", arn).delete_log_group(logGroupName=self._path(arn)[0])

    def _delete_secretsmanager_secret(self, arn):
        secrets = self.client("secretsmanager", arn)
        try:
            secrets.delete_secret(SecretId=arn, ForceDeleteWithoutRecovery=True)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "InvalidRequestException":
                raise
            if not secrets.describe_secret(SecretId=arn).get("DeletedDate"):
                raise

    def _delete_kms_key(self, arn):
        kms = self.client("kms", arn)
        key_id = self._path(arn)[0]
        state = kms.describe_key(KeyId=key_id)["KeyMetadata"]["KeyState"]
        if state in ("PendingDeletion", "PendingReplicaDeletion"):
            return
        kms.schedule_key_deletion(KeyId=key_id, PendingWindowInDays=7)

    def _delete_dynamodb_table(self, arn):
        self.client("dynamodb", arn).delete_table(TableName=self._path(arn)[0])

    # IAM (Launchpad's own access is skipped above; these are roles Terraform made for the workload)
    def _delete_iam_role(self, arn):
        name = self._path(arn)[-1]
        iam = self.client("iam", arn)
        for policy in iam.list_attached_role_policies(RoleName=name)["AttachedPolicies"]:
            iam.detach_role_policy(RoleName=name, PolicyArn=policy["PolicyArn"])
        for policy_name in iam.list_role_policies(RoleName=name)["PolicyNames"]:
            iam.delete_role_policy(RoleName=name, PolicyName=policy_name)
        for profile in iam.list_instance_profiles_for_role(RoleName=name)["InstanceProfiles"]:
            iam.remove_role_from_instance_profile(InstanceProfileName=profile["InstanceProfileName"], RoleName=name)
        iam.delete_role(RoleName=name)

    def _delete_iam_instance_profile(self, arn):
        name = self._path(arn)[-1]
        iam = self.client("iam", arn)
        profile = iam.get_instance_profile(InstanceProfileName=name)["InstanceProfile"]
        for role in profile.get("Roles", []):
            iam.remove_role_from_instance_profile(InstanceProfileName=name, RoleName=role["RoleName"])
        iam.delete_instance_profile(InstanceProfileName=name)

    def _delete_iam_policy(self, arn):
        iam = self.client("iam", arn)
        entities = iam.list_entities_for_policy(PolicyArn=arn)
        for role in entities.get("PolicyRoles", []):
            iam.detach_role_policy(RoleName=role["RoleName"], PolicyArn=arn)
        for user in entities.get("PolicyUsers", []):
            iam.detach_user_policy(UserName=user["UserName"], PolicyArn=arn)
        for group in entities.get("PolicyGroups", []):
            iam.detach_group_policy(GroupName=group["GroupName"], PolicyArn=arn)
        for version in iam.list_policy_versions(PolicyArn=arn)["Versions"]:
            if not version["IsDefaultVersion"]:
                iam.delete_policy_version(PolicyArn=arn, VersionId=version["VersionId"])
        iam.delete_policy(PolicyArn=arn)
