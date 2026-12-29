"""AWS ActionPort: start, stop and reboot EC2 instances, add/change/remove tags on the resource types
the inventory lists, and delete three kinds of leftovers that AWS itself refuses to delete while
they are in use (an unattached EBS volume, an unused security group, an unassociated Elastic IP).

Every call re-reads the resource live first: tags (a Launchpad-managed resource is refused for every
action) and state (idempotency, and "is it really unattached"). The grants already exist under the
policy's ec2:*, rds:*, s3:*, ecs:*, ecr:*, elasticloadbalancing:*, logs:*, elasticache:* and
cloudfront tag statements, so this adds no permission; a role that was narrowed answers
AccessDenied, reported as `grant_missing`."""
from __future__ import annotations

import re
from dataclasses import replace

from api.cloud_providers.actions import (
    OUTCOME_ALREADY,
    OUTCOME_DONE,
    REASON_MANAGED,
    ActionGrantMissing,
    ActionInvalid,
    ActionPort,
    ActionRefused,
    ActionRequest,
    ActionResult,
    ActionSpec,
    Availability,
    validate_tag_edits,
)
from api.cloud_providers.aws.discovery import DENIED_CODES, _managed

KIND_INSTANCE = "ec2:instance"
KIND_VOLUME = "ec2:volume"
KIND_SECURITY_GROUP = "ec2:security-group"
KIND_ELASTIC_IP = "ec2:elastic-ip"
EC2_TAGGABLE = (
    KIND_INSTANCE, KIND_VOLUME, KIND_SECURITY_GROUP, KIND_ELASTIC_IP, "ec2:vpc", "ec2:subnet",
    "ec2:route-table", "ec2:internet-gateway", "ec2:natgateway", "ec2:vpc-endpoint",
    "ec2:vpc-peering-connection", "ec2:network-acl", "ec2:transit-gateway-attachment",
)
TAG_KINDS = (
    *EC2_TAGGABLE, "s3:bucket", "rds:db", "rds:cluster", "elasticache:replicationgroup", "ecs:cluster",
    "ecr:repository", "elasticloadbalancing:loadbalancer", "cloudfront:distribution", "logs:log-group",
)

# Instances that something else keeps alive: stopping one only makes its group replace it.
GROUP_MEMBER_TAGS = ("aws:autoscaling:groupName", "eks:cluster-name", "aws:eks:cluster-name", "eks:nodegroup-name")

_TAG_ACTIONS = (
    "ec2:CreateTags", "ec2:DeleteTags", "s3:PutBucketTagging", "rds:AddTagsToResource",
    "rds:RemoveTagsFromResource", "ecs:TagResource", "ecs:UntagResource", "ecr:TagResource",
    "ecr:UntagResource", "elasticloadbalancing:AddTags", "elasticloadbalancing:RemoveTags",
    "cloudfront:TagResource", "cloudfront:UntagResource", "logs:TagResource", "logs:UntagResource",
    "elasticache:AddTagsToResource", "elasticache:RemoveTagsFromResource",
)

CATALOG = (
    ActionSpec(
        id="start", label="Start", kinds=(KIND_INSTANCE,), title="Start this instance?",
        consequence="{name} starts and AWS bills for it again. A public IP address that is not an Elastic IP changes.",
        needs=("ec2:DescribeInstances", "ec2:StartInstances"),
    ),
    ActionSpec(
        id="stop", label="Stop", kinds=(KIND_INSTANCE,), title="Stop this instance?",
        consequence=(
            "{name} shuts down. Anything running on it goes offline until you start it again and its memory is lost. "
            "Disk data on its volumes is kept. A public IP address that is not an Elastic IP changes on the next start."
        ),
        needs=("ec2:DescribeInstances", "ec2:StopInstances"),
    ),
    ActionSpec(
        id="reboot", label="Reboot", kinds=(KIND_INSTANCE,), title="Reboot this instance?",
        consequence="{name} restarts. Anything running on it is offline for a minute or two. Disk data is kept.",
        needs=("ec2:DescribeInstances", "ec2:RebootInstances"),
    ),
    ActionSpec(
        id="tags", label="Edit tags", kinds=TAG_KINDS, title="Save tag changes?",
        consequence=(
            "The tags on {name} change. Tags do not change how it runs, but cost reports, automation and access "
            "rules that read them will see the new values."
        ),
        needs=_TAG_ACTIONS,
    ),
    ActionSpec(
        id="delete", label="Delete volume", kinds=(KIND_VOLUME,), title="Delete this volume?",
        consequence="{name} and all the data on it are deleted for good. No snapshot is taken. This cannot be undone.",
        destructive=True, typed_confirmation=True, needs=("ec2:DescribeVolumes", "ec2:DeleteVolume"),
    ),
    ActionSpec(
        id="delete", label="Delete security group", kinds=(KIND_SECURITY_GROUP,), title="Delete this security group?",
        consequence=(
            "{name} is deleted. AWS refuses while an instance, load balancer or other group still uses it, "
            "so nothing running can lose its firewall. This cannot be undone."
        ),
        destructive=True, typed_confirmation=True,
        needs=("ec2:DescribeSecurityGroups", "ec2:DescribeNetworkInterfaces", "ec2:DeleteSecurityGroup"),
    ),
    ActionSpec(
        id="delete", label="Release Elastic IP", kinds=(KIND_ELASTIC_IP,), title="Release this Elastic IP?",
        consequence=(
            "{name} goes back to AWS. You are not guaranteed to get the same address again, and anything "
            "that points at it (DNS records, allow-lists) stops working. This cannot be undone."
        ),
        destructive=True, typed_confirmation=True, needs=("ec2:DescribeAddresses", "ec2:ReleaseAddress"),
    ),
)

_ARN_KINDS = {
    "s3:bucket": "s3", "rds:db": "rds", "rds:cluster": "rds", "elasticache:replicationgroup": "elasticache",
    "ecs:cluster": "ecs", "ecr:repository": "ecr", "elasticloadbalancing:loadbalancer": "elasticloadbalancing",
    "cloudfront:distribution": "cloudfront", "logs:log-group": "logs",
}
_EC2_ID_PREFIX = {
    KIND_INSTANCE: "i", KIND_VOLUME: "vol", KIND_SECURITY_GROUP: "sg", KIND_ELASTIC_IP: "eipalloc", "ec2:vpc": "vpc",
    "ec2:subnet": "subnet", "ec2:route-table": "rtb", "ec2:internet-gateway": "igw", "ec2:natgateway": "nat",
    "ec2:vpc-endpoint": "vpce", "ec2:vpc-peering-connection": "pcx", "ec2:network-acl": "acl",
    "ec2:transit-gateway-attachment": "tgw-attach",
}
_NOT_FOUND = {
    "InvalidInstanceID.NotFound", "InvalidVolume.NotFound", "InvalidGroup.NotFound", "InvalidAllocationID.NotFound",
    "NoSuchBucket", "ResourceNotFoundException", "DBInstanceNotFound", "DBClusterNotFoundFault", "NoSuchEntity",
    "RepositoryNotFoundException", "LoadBalancerNotFound", "NoSuchDistribution", "ClusterNotFoundException",
    "ReplicationGroupNotFoundFault",
}
_NEEDED = re.compile(r"perform:\s*([a-zA-Z0-9]+:[A-Za-z0-9*]+)")
_STATUS_TEXT = {"start": "running", "stop": "stopped", "reboot": "running"}


def reserved_tag(key: str) -> bool:
    key = key.lower()
    return key.startswith(("aws:", "launchpad:", "launchpad-", "launchpad.dev/")) or key == "managedby"


def _code(error) -> str:
    return str((getattr(error, "response", None) or {}).get("Error", {}).get("Code") or "")


class AwsActionPort(ActionPort):
    provider_id = "aws"

    def catalog(self) -> tuple:
        return CATALOG

    # ── what the drawer shows ───────────────────────────────────────────────────

    def availability(self, item) -> list:
        out = []
        for spec in CATALOG:
            if item.kind not in spec.kinds:
                continue
            reason = REASON_MANAGED if item.launchpad_managed else self._state_reason(spec, item)
            out.append(Availability(spec.id, enabled=reason is None, reason=reason))
        return out

    @staticmethod
    def _state_reason(spec, item) -> str | None:
        status = (item.status or "").lower()
        if spec.id == "start" and status not in ("stopped",):
            return "It is not stopped." if status != "running" else "It is already running."
        if spec.id in ("stop", "reboot") and status != "running":
            return "It is not running."
        if spec.id == "delete" and item.kind == KIND_VOLUME and status != "available":
            return "It is attached to an instance. Detach it first."
        if spec.id == "delete" and item.kind == KIND_ELASTIC_IP and status != "unattached":
            return "It is attached. Disassociate it first."
        return None

    # ── validation before a credential is opened ────────────────────────────────

    def check_request(self, request: ActionRequest, item) -> ActionRequest:
        spec = self.spec(request.action, request.kind)
        if spec is None:
            raise ActionInvalid(f"{request.action!r} is not an action for {request.kind}.")
        if item.launchpad_managed:
            raise ActionRefused(REASON_MANAGED, code="managed")
        self._check_id(request)
        if spec.id == "tags":
            cleaned, removals = validate_tag_edits(request.tags_set, request.tags_remove, reserved=reserved_tag)
            return replace(request, tags_set=cleaned, tags_remove=removals)
        if spec.typed_confirmation:
            self._check_confirmation(request, {item.id, item.name})
        return request

    @staticmethod
    def _check_id(request) -> None:
        service = _ARN_KINDS.get(request.kind)
        if service is not None:
            if not request.resource_id.startswith(f"arn:aws:{service}:"):
                raise ActionInvalid("That is not a resource id of this kind.")
        elif not re.fullmatch(rf"{_EC2_ID_PREFIX.get(request.kind, '!')}-[0-9a-f]{{8,17}}", request.resource_id):
            raise ActionInvalid("That is not a resource id of this kind.")

    @staticmethod
    def _check_confirmation(request, accepted) -> None:
        typed = (request.confirm_name or "").strip()
        if not typed or typed not in {a for a in accepted if a}:
            raise ActionRefused("Type the resource's name exactly to confirm.", code="confirmation_mismatch")

    # ── demo ────────────────────────────────────────────────────────────────────

    def demo_effect(self, item, request: ActionRequest):
        if request.action == "delete":
            return None
        if request.action == "tags":
            tags = {k: v for k, v in item.tags.items() if k not in request.tags_remove}
            tags.update(request.tags_set)
            return replace(item, tags=tags)
        return replace(item, status=_STATUS_TEXT[request.action])

    # ── real calls ──────────────────────────────────────────────────────────────

    def perform(self, credentials: dict, request: ActionRequest) -> ActionResult:
        spec = self.spec(request.action, request.kind)
        if spec is None:
            raise ActionInvalid(f"{request.action!r} is not an action for {request.kind}.")
        self._check_id(request)
        try:
            return self._dispatch(credentials, spec, request)
        except (ActionRefused, ActionInvalid, ActionGrantMissing):
            raise
        except Exception as error:
            code = _code(error)
            if code in DENIED_CODES:
                named = _NEEDED.search(str(error))
                needed = (named.group(1),) if named else spec.needs
                raise ActionGrantMissing(
                    "Your AWS role is not allowed to do this"
                    + (f" ({named.group(1)} was refused)" if named else "")
                    + ". Allow actions: run Refresh policy from the infrastructure page in AWS CloudShell. "
                    "If the policy is current, a service control policy or permissions boundary in your account blocks it.",
                    needs=needed,
                ) from error
            if code in _NOT_FOUND:
                raise ActionRefused("That resource no longer exists in your account. Refresh the list.", code="not_found") from error
            raise

    def _client(self, credentials, service, region):
        import boto3
        from botocore.config import Config

        session = boto3.Session(
            aws_access_key_id=credentials["AWS_ACCESS_KEY_ID"],
            aws_secret_access_key=credentials["AWS_SECRET_ACCESS_KEY"],
            aws_session_token=credentials.get("AWS_SESSION_TOKEN"),
            region_name=region or "us-east-1",
        )
        return session.client(service, config=Config(
            connect_timeout=5, read_timeout=20, retries={"max_attempts": 2, "mode": "standard"},
        ))

    def _dispatch(self, credentials, spec, request) -> ActionResult:
        if spec.id in ("start", "stop", "reboot"):
            return self._instance(self._client(credentials, "ec2", request.region), spec.id, request)
        if spec.id == "tags":
            return self._tags(credentials, request)
        ec2 = self._client(credentials, "ec2", request.region)
        if request.kind == KIND_VOLUME:
            return self._delete_volume(ec2, request)
        if request.kind == KIND_SECURITY_GROUP:
            return self._delete_security_group(ec2, request)
        return self._release_address(ec2, request)

    @staticmethod
    def _refuse_managed(tags: dict) -> None:
        managed, _ = _managed(tags)
        if managed or any(k.startswith(("launchpad:", "launchpad-", "launchpad.dev/")) for k in tags):
            raise ActionRefused(REASON_MANAGED, code="managed")

    @staticmethod
    def _tag_map(raw) -> dict:
        return {str(t.get("Key")): str(t.get("Value", "")) for t in (raw or [])}

    # instances

    def _instance(self, ec2, action, request) -> ActionResult:
        reservations = ec2.describe_instances(InstanceIds=[request.resource_id])["Reservations"]
        instance = reservations[0]["Instances"][0]
        tags = self._tag_map(instance.get("Tags"))
        self._refuse_managed(tags)
        name = tags.get("Name") or request.resource_id
        state = instance["State"]["Name"]
        if state in ("terminated", "shutting-down"):
            raise ActionRefused(f"{name} is terminated.", code="wrong_state")
        ids = [request.resource_id]
        if action == "start":
            if state in ("running", "pending"):
                return ActionResult(OUTCOME_ALREADY, f"{name} is already running.", name, state)
            if state == "stopping":
                raise ActionRefused(f"{name} is still stopping. Try again in a minute.", code="wrong_state")
            ec2.start_instances(InstanceIds=ids)
            return ActionResult(OUTCOME_DONE, f"{name} is starting.", name, "pending")
        if action == "stop":
            member = next((k for k in GROUP_MEMBER_TAGS if k in tags), None)
            if member:
                raise ActionRefused(
                    f"{name} belongs to a group that replaces stopped instances ({tags[member]}). Scale the group instead.",
                    code="group_member",
                )
            if state in ("stopped", "stopping"):
                return ActionResult(OUTCOME_ALREADY, f"{name} is already stopped.", name, state)
            ec2.stop_instances(InstanceIds=ids)
            return ActionResult(OUTCOME_DONE, f"{name} is stopping.", name, "stopping")
        if state != "running":
            raise ActionRefused(f"{name} is {state}, so it cannot be rebooted. Start it first.", code="wrong_state")
        ec2.reboot_instances(InstanceIds=ids)
        return ActionResult(OUTCOME_DONE, f"{name} is rebooting.", name, "running")

    # deletes

    def _delete_volume(self, ec2, request) -> ActionResult:
        try:
            volume = ec2.describe_volumes(VolumeIds=[request.resource_id])["Volumes"][0]
        except Exception as error:
            if _code(error) == "InvalidVolume.NotFound":
                return ActionResult(OUTCOME_ALREADY, "That volume is already gone.", request.resource_id)
            raise
        tags = self._tag_map(volume.get("Tags"))
        self._refuse_managed(tags)
        name = tags.get("Name") or request.resource_id
        self._check_confirmation(request, {request.resource_id, tags.get("Name")})
        if volume.get("State") != "available" or volume.get("Attachments"):
            raise ActionRefused(f"{name} is attached to an instance. Detach it first.", code="in_use")
        try:
            ec2.delete_volume(VolumeId=request.resource_id)
        except Exception as error:
            if _code(error) == "InvalidVolume.NotFound":
                return ActionResult(OUTCOME_ALREADY, f"{name} is already gone.", name)
            if _code(error) == "VolumeInUse":
                raise ActionRefused(f"{name} is in use. Detach it first.", code="in_use") from error
            raise
        return ActionResult(OUTCOME_DONE, f"{name} was deleted.", name)

    def _delete_security_group(self, ec2, request) -> ActionResult:
        try:
            group = ec2.describe_security_groups(GroupIds=[request.resource_id])["SecurityGroups"][0]
        except Exception as error:
            if _code(error) == "InvalidGroup.NotFound":
                return ActionResult(OUTCOME_ALREADY, "That security group is already gone.", request.resource_id)
            raise
        tags = self._tag_map(group.get("Tags"))
        self._refuse_managed(tags)
        name = tags.get("Name") or group.get("GroupName") or request.resource_id
        self._check_confirmation(request, {request.resource_id, group.get("GroupName"), tags.get("Name")})
        if group.get("GroupName") == "default":
            raise ActionRefused("The default security group of a VPC cannot be deleted.", code="in_use")
        users = ec2.describe_network_interfaces(
            Filters=[{"Name": "group-id", "Values": [request.resource_id]}], MaxResults=5,
        )["NetworkInterfaces"]
        if users:
            raise ActionRefused(
                f"{name} is still used by {len(users)}+ network interface(s) (instances, load balancers, endpoints). "
                "Move them to another group first.", code="in_use",
            )
        try:
            ec2.delete_security_group(GroupId=request.resource_id)
        except Exception as error:
            if _code(error) == "InvalidGroup.NotFound":
                return ActionResult(OUTCOME_ALREADY, f"{name} is already gone.", name)
            if _code(error) == "DependencyViolation":
                raise ActionRefused(
                    f"{name} is still referenced by another security group's rules or by a resource. Remove those first.",
                    code="in_use",
                ) from error
            raise
        return ActionResult(OUTCOME_DONE, f"{name} was deleted.", name)

    def _release_address(self, ec2, request) -> ActionResult:
        try:
            address = ec2.describe_addresses(AllocationIds=[request.resource_id])["Addresses"][0]
        except Exception as error:
            if _code(error) == "InvalidAllocationID.NotFound":
                return ActionResult(OUTCOME_ALREADY, "That Elastic IP is already released.", request.resource_id)
            raise
        tags = self._tag_map(address.get("Tags"))
        self._refuse_managed(tags)
        name = address.get("PublicIp") or request.resource_id
        self._check_confirmation(request, {request.resource_id, address.get("PublicIp"), tags.get("Name")})
        if address.get("AssociationId") or address.get("InstanceId") or address.get("NetworkInterfaceId"):
            raise ActionRefused(f"{name} is attached to a resource. Disassociate it first.", code="in_use")
        ec2.release_address(AllocationId=request.resource_id)
        return ActionResult(OUTCOME_DONE, f"{name} was released.", name)

    # tags

    def _tags(self, credentials, request) -> ActionResult:
        cleaned, removals = validate_tag_edits(request.tags_set, request.tags_remove, reserved=reserved_tag)
        backend = _backend_for(request.kind)
        client = backend.client(self, credentials, request)
        current = backend.read(client, request.resource_id)
        self._refuse_managed(current)
        changes = {k: v for k, v in cleaned.items() if current.get(k) != v}
        gone = [k for k in removals if k in current]
        name = current.get("Name") or request.resource_id
        if not changes and not gone:
            return ActionResult(OUTCOME_ALREADY, f"{name} already has those tags.", name)
        backend.write(client, request.resource_id, current, changes, gone)
        parts = []
        if changes:
            parts.append(f"{len(changes)} tag(s) saved")
        if gone:
            parts.append(f"{len(gone)} removed")
        return ActionResult(OUTCOME_DONE, f"{name}: {', '.join(parts)}.", name)


class _TagBackend:
    """Read the live tags of one resource and apply a change, for one service."""

    service = ""

    def client(self, port, credentials, request):
        return port._client(credentials, self.service, request.region)

    def read(self, client, rid) -> dict:
        raise NotImplementedError

    def write(self, client, rid, current, changes, gone) -> None:
        raise NotImplementedError


class _Ec2Tags(_TagBackend):
    service = "ec2"

    def read(self, client, rid):
        found = {}
        for page in client.get_paginator("describe_tags").paginate(Filters=[{"Name": "resource-id", "Values": [rid]}]):
            found.update({t["Key"]: t.get("Value", "") for t in page["Tags"]})
        return found

    def write(self, client, rid, current, changes, gone):
        if changes:
            client.create_tags(Resources=[rid], Tags=[{"Key": k, "Value": v} for k, v in changes.items()])
        if gone:
            client.delete_tags(Resources=[rid], Tags=[{"Key": k} for k in gone])


class _S3Tags(_TagBackend):
    service = "s3"

    def client(self, port, credentials, request):
        probe = port._client(credentials, "s3", "us-east-1")
        bucket = request.resource_id.split(":::", 1)[-1]
        location = probe.get_bucket_location(Bucket=bucket).get("LocationConstraint")
        region = {None: "us-east-1", "": "us-east-1", "EU": "eu-west-1"}.get(location, location)
        return port._client(credentials, "s3", region)

    def read(self, client, rid):
        try:
            tagging = client.get_bucket_tagging(Bucket=rid.split(":::", 1)[-1])
        except Exception as error:
            if _code(error) == "NoSuchTagSet":
                return {}
            raise
        return {t["Key"]: t.get("Value", "") for t in tagging["TagSet"]}

    def write(self, client, rid, current, changes, gone):
        merged = {k: v for k, v in current.items() if k not in gone}
        merged.update(changes)
        bucket = rid.split(":::", 1)[-1]
        if not merged:
            client.delete_bucket_tagging(Bucket=bucket)
            return
        client.put_bucket_tagging(Bucket=bucket, Tagging={"TagSet": [{"Key": k, "Value": v} for k, v in merged.items()]})


class _ListTags(_TagBackend):
    """Services with list_tags_for_resource / add / remove under varying parameter names."""

    def __init__(self, service, *, arg, list_key, add, remove, remove_arg, case="Key", region=None):
        self.service, self.arg, self.list_key = service, arg, list_key
        self.add, self.remove, self.remove_arg, self.case, self.fixed_region = add, remove, remove_arg, case, region

    def client(self, port, credentials, request):
        return port._client(credentials, self.service, self.fixed_region or request.region)

    @staticmethod
    def _arn(rid):
        return rid.removesuffix(":*")

    def read(self, client, rid):
        raw = client.list_tags_for_resource(**{self.arg: self._arn(rid)})[self.list_key]
        if isinstance(raw, dict) and set(raw) == {"Items"}:
            raw = raw["Items"]
        if isinstance(raw, dict):
            return {str(k): str(v) for k, v in raw.items()}
        return {str(t.get("Key", t.get("key"))): str(t.get("Value", t.get("value", ""))) for t in raw}

    def _shape(self, tags: dict):
        if self.case == "dict":
            return tags
        if self.case == "cloudfront":
            return {"Items": [{"Key": k, "Value": v} for k, v in tags.items()]}
        if self.case == "key":
            return [{"key": k, "value": v} for k, v in tags.items()]
        return [{"Key": k, "Value": v} for k, v in tags.items()]

    def write(self, client, rid, current, changes, gone):
        arn = self._arn(rid)
        if changes:
            getattr(client, self.add[0])(**{self.arg: arn, self.add[1]: self._shape(changes)})
        if gone:
            keys = {"Items": list(gone)} if self.case == "cloudfront" else list(gone)
            getattr(client, self.remove)(**{self.arg: arn, self.remove_arg: keys})


class _ElbTags(_TagBackend):
    service = "elbv2"

    def read(self, client, rid):
        descriptions = client.describe_tags(ResourceArns=[rid])["TagDescriptions"]
        return {t["Key"]: t.get("Value", "") for d in descriptions for t in d.get("Tags", [])}

    def write(self, client, rid, current, changes, gone):
        if changes:
            client.add_tags(ResourceArns=[rid], Tags=[{"Key": k, "Value": v} for k, v in changes.items()])
        if gone:
            client.remove_tags(ResourceArns=[rid], TagKeys=list(gone))


_BACKENDS = {
    "s3:bucket": _S3Tags(),
    "rds:db": _ListTags("rds", arg="ResourceName", list_key="TagList", add=("add_tags_to_resource", "Tags"),
                        remove="remove_tags_from_resource", remove_arg="TagKeys"),
    "elasticache:replicationgroup": _ListTags(
        "elasticache", arg="ResourceName", list_key="TagList", add=("add_tags_to_resource", "Tags"),
        remove="remove_tags_from_resource", remove_arg="TagKeys"),
    "ecs:cluster": _ListTags("ecs", arg="resourceArn", list_key="tags", add=("tag_resource", "tags"),
                             remove="untag_resource", remove_arg="tagKeys", case="key"),
    "ecr:repository": _ListTags("ecr", arg="resourceArn", list_key="tags", add=("tag_resource", "tags"),
                                remove="untag_resource", remove_arg="tagKeys"),
    "elasticloadbalancing:loadbalancer": _ElbTags(),
    "cloudfront:distribution": _ListTags(
        "cloudfront", arg="Resource", list_key="Tags", add=("tag_resource", "Tags"),
        remove="untag_resource", remove_arg="TagKeys", case="cloudfront", region="us-east-1"),
    "logs:log-group": _ListTags("logs", arg="resourceArn", list_key="tags", add=("tag_resource", "tags"),
                                remove="untag_resource", remove_arg="tagKeys", case="dict"),
}
_BACKENDS["rds:cluster"] = _BACKENDS["rds:db"]


def _backend_for(kind) -> _TagBackend:
    if kind in EC2_TAGGABLE:
        return _EC2
    return _BACKENDS[kind]


_EC2 = _Ec2Tags()
