"""AWS DiscoveryPort against stubbed clients: every read is list/describe/get, denials become
section data per service, a cluster whose describe is denied stays listed as limited, tags decide
launchpad_managed, networks link their rows and raise the SRE flags, and nothing secret-shaped is
carried."""
import json
import types
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar

import pytest
from api.cloud_providers import discovery as d
from api.cloud_providers import findings
from api.cloud_providers.aws.discovery import ACTIONS, SERVICE_ACTIONS, AwsDiscoveryPort
from botocore.exceptions import ClientError

CORE = d.CORE_CATEGORIES

CREDS = {"AWS_ACCESS_KEY_ID": "AKIA", "AWS_SECRET_ACCESS_KEY": "s", "AWS_SESSION_TOKEN": "t"}
REGION = "us-east-2"
NOW = datetime(2025, 3, 1, 12, 0, tzinfo=UTC)


def _denied(op):
    return ClientError({"Error": {"Code": "AccessDeniedException", "Message": "no"}}, op)


class _Paginator:
    def __init__(self, pages):
        self._pages = pages

    def paginate(self, **kwargs):
        pages = self._pages(**kwargs) if callable(self._pages) else self._pages
        yield from pages


class _Client:
    """A boto3-like client built from {operation: result-or-callable}. Paginated operations
    take a list of pages. Records every operation name, so a test can prove nothing but
    list/describe was called."""

    calls: ClassVar[list] = []

    def __init__(self, ops):
        self._ops = ops

    def get_paginator(self, operation):
        self.calls.append(operation)
        value = self._ops[operation]
        if isinstance(value, Exception):
            def raise_it(**kwargs):
                raise value
            return _Paginator(raise_it)
        return _Paginator(value)

    def __getattr__(self, name):
        if name.startswith("_") or name not in self._ops:
            raise AttributeError(name)

        def call(**kwargs):
            self.calls.append(name)
            value = self._ops[name]
            if isinstance(value, Exception):
                raise value
            return value(**kwargs) if callable(value) else value
        return call


def _port(clients, monkeypatch):
    port = AwsDiscoveryPort()
    _Client.calls = []
    monkeypatch.setattr(port, "_session", lambda credentials, region: types.SimpleNamespace(region=region))
    monkeypatch.setattr(port, "_client", lambda session, service, scope: clients[service])
    return port


def _happy_clients():
    return {
        "eks": _Client({
            "list_clusters": [{"clusters": ["prod", "lp-infra"]}],
            "describe_cluster": lambda name: {"cluster": {
                "name": name, "arn": f"arn:aws:eks:{REGION}:1:cluster/{name}", "status": "ACTIVE", "version": "1.31",
                "createdAt": NOW, "tags": {"launchpad:infra": "0193-infra"} if name == "lp-infra" else {"team": "a"},
                "computeConfig": {"enabled": name == "lp-infra"},
            }},
            "list_nodegroups": [{"nodegroups": ["ng-a", "ng-b"]}],
            "describe_nodegroup": lambda clusterName, nodegroupName: {"nodegroup": {"scalingConfig": {"desiredSize": 2}}},
            "list_fargate_profiles": [{"fargateProfileNames": ["fp"]}],
        }),
        "ecs": _Client({
            "list_clusters": [{"clusterArns": [f"arn:aws:ecs:{REGION}:1:cluster/legacy"]}],
            "describe_clusters": {"clusters": [{
                "clusterArn": f"arn:aws:ecs:{REGION}:1:cluster/legacy", "clusterName": "legacy", "status": "ACTIVE",
                "runningTasksCount": 3, "activeServicesCount": 2, "registeredContainerInstancesCount": 0,
                "tags": [{"key": "ManagedBy", "value": "launchpad"}],
            }]},
        }),
        "rds": _Client({
            "describe_db_instances": [{"DBInstances": [{
                "DBInstanceIdentifier": "orders", "DBInstanceArn": f"arn:aws:rds:{REGION}:1:db:orders",
                "DBInstanceStatus": "available", "Engine": "postgres", "EngineVersion": "16.4",
                "DBInstanceClass": "db.t4g.micro", "InstanceCreateTime": NOW, "MasterUsername": "admin",
                "Endpoint": {"Address": "orders.x.rds.amazonaws.com"}, "TagList": [],
            }]}],
            "describe_db_clusters": [{"DBClusters": [{
                "DBClusterIdentifier": "docs", "DBClusterArn": f"arn:aws:rds:{REGION}:1:cluster:docs", "Status": "available",
                "Engine": "docdb", "EngineVersion": "5.0.0", "ClusterCreateTime": NOW,
                "DBClusterMembers": [{}, {}], "TagList": [{"Key": "launchpad:managed", "Value": "true"}],
            }]}],
        }),
        "elasticache": _Client({
            "describe_replication_groups": [{"ReplicationGroups": [{
                "ReplicationGroupId": "sessions", "ARN": f"arn:aws:elasticache:{REGION}:1:replicationgroup:sessions",
                "Status": "available", "MemberClusters": ["a", "b"], "CacheNodeType": "cache.t4g.micro",
                "ReplicationGroupCreateTime": NOW, "AuthTokenEnabled": True,
            }]}],
        }),
        "elbv2": _Client({
            "describe_load_balancers": [{"LoadBalancers": [{
                "LoadBalancerArn": f"arn:aws:elasticloadbalancing:{REGION}:1:loadbalancer/app/web/abc",
                "LoadBalancerName": "web", "DNSName": "web-1.elb.amazonaws.com", "Type": "application",
                "Scheme": "internet-facing", "State": {"Code": "active"}, "CreatedTime": NOW,
            }]}],
            "describe_tags": {"TagDescriptions": [{
                "ResourceArn": f"arn:aws:elasticloadbalancing:{REGION}:1:loadbalancer/app/web/abc",
                "Tags": [{"Key": "launchpad:infra", "Value": "0193-infra"}],
            }]},
            "describe_listeners": {"Listeners": [{"Protocol": "HTTPS", "Port": 443, "Certificates": [{}],
                                                  "DefaultActions": [{"Type": "forward"}]}]},
            "describe_target_groups": {"TargetGroups": [{"TargetGroupArn": "tg-1", "TargetGroupName": "web", "Protocol": "HTTP",
                                                         "Port": 8080, "TargetType": "ip"}]},
            "describe_target_health": {"TargetHealthDescriptions": [{"TargetHealth": {"State": "healthy"}},
                                                                    {"TargetHealth": {"State": "unhealthy"}}]},
        }),
        "ec2": _Client(_ec2_ops()),
        "autoscaling": _Client({
            "describe_auto_scaling_groups": [{"AutoScalingGroups": [{
                "AutoScalingGroupName": "workers", "AutoScalingGroupARN": f"arn:aws:autoscaling:{REGION}:1:asg/workers",
                "MinSize": 1, "MaxSize": 4, "DesiredCapacity": 2, "VPCZoneIdentifier": "subnet-priv,subnet-priv2",
                "Instances": [{"InstanceId": "i-run", "HealthStatus": "Healthy", "LifecycleState": "InService"}],
                "AvailabilityZones": [f"{REGION}a"], "Tags": [{"Key": "team", "Value": "a"}], "CreatedTime": NOW,
            }]}],
        }),
        "s3": _Client({
            "list_buckets": {"Buckets": [{"Name": "tidy", "CreationDate": NOW}, {"Name": "open-site", "CreationDate": NOW}]},
            "get_bucket_location": lambda Bucket: {"LocationConstraint": REGION if Bucket == "tidy" else None},
            "get_public_access_block": lambda Bucket: ({"PublicAccessBlockConfiguration": {
                "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True}}
                if Bucket == "tidy" else _raise(ClientError({"Error": {"Code": "NoSuchPublicAccessBlockConfiguration"}}, "x"))),
            "get_bucket_policy_status": lambda Bucket: ({"PolicyStatus": {"IsPublic": Bucket == "open-site"}}),
            "get_bucket_versioning": lambda Bucket: {"Status": "Enabled"} if Bucket == "tidy" else {},
            "get_bucket_encryption": lambda Bucket: ({"ServerSideEncryptionConfiguration": {"Rules": [
                {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms"}}]}} if Bucket == "tidy"
                else _raise(ClientError({"Error": {"Code": "ServerSideEncryptionConfigurationNotFoundError"}}, "x"))),
            "get_bucket_tagging": lambda Bucket: ({"TagSet": [{"Key": "launchpad:infra", "Value": "0193-infra"}]} if Bucket == "tidy"
                                                  else _raise(ClientError({"Error": {"Code": "NoSuchTagSet"}}, "x"))),
        }),
        "ecr": _Client({
            "describe_repositories": [{"repositories": [{
                "repositoryName": "api", "repositoryArn": f"arn:aws:ecr:{REGION}:1:repository/api", "registryId": "1",
                "repositoryUri": f"1.dkr.ecr.{REGION}.amazonaws.com/api", "imageTagMutability": "IMMUTABLE",
                "imageScanningConfiguration": {"scanOnPush": True}, "encryptionConfiguration": {"encryptionType": "AES256"},
                "createdAt": NOW,
            }]}],
            "list_images": lambda repositoryName, maxResults: {"imageIds": [{"imageDigest": "a"}, {"imageDigest": "b"}]},
            "list_tags_for_resource": lambda resourceArn: {"tags": [{"Key": "team", "Value": "a"}]},
        }),
        "route53": _Client({
            "list_hosted_zones": [{"HostedZones": [{"Id": "/hostedzone/Z1", "Name": "example.com.", "ResourceRecordSetCount": 12,
                                                    "Config": {"PrivateZone": False}}]}],
        }),
        "cloudfront": _Client({
            "list_distributions": [{"DistributionList": {"Items": [{
                "Id": "E1", "ARN": "arn:aws:cloudfront::1:distribution/E1", "DomainName": "d1.cloudfront.net", "Status": "Deployed",
                "Enabled": True, "Aliases": {"Items": ["www.example.com"]}, "Origins": {"Items": [{"Id": "alb", "DomainName": "web-1.elb.amazonaws.com"}]},
                "PriceClass": "PriceClass_100", "HttpVersion": "http2", "LastModifiedTime": NOW,
            }]}}],
        }),
        "iam": _Client({
            "get_account_summary": {"SummaryMap": {"Roles": 12, "Users": 2, "Groups": 1, "Policies": 5, "AccountMFAEnabled": 1}},
            "get_role": lambda RoleName: {"Role": {"Arn": f"arn:aws:iam::1:role/{RoleName}", "CreateDate": NOW, "MaxSessionDuration": 3600,
                                                   "RoleLastUsed": {"LastUsedDate": NOW, "Region": REGION},
                                                   "AssumeRolePolicyDocument": {"Statement": [{"Principal": {"Federated": "x"}}]}}},
            "list_attached_role_policies": lambda RoleName: {"AttachedPolicies": [{"PolicyName": "LaunchpadDeploymentPolicy"}]},
            "list_role_policies": lambda RoleName: {"PolicyNames": []},
        }),
        "cloudwatch": _Client({
            "describe_alarms": [{"MetricAlarms": [{"AlarmName": "cpu", "AlarmArn": f"arn:aws:cloudwatch:{REGION}:1:alarm:cpu", "StateValue": "ALARM",
                                                   "Namespace": "AWS/EC2", "MetricName": "CPUUtilization", "Threshold": 80.0,
                                                   "Statistic": "Average", "ComparisonOperator": "GreaterThanThreshold",
                                                   "ActionsEnabled": True, "AlarmActions": ["arn:sns"]}]}],
        }),
        "logs": _Client({
            "describe_log_groups": [{"logGroups": [
                {"logGroupName": "/ecs/web", "arn": f"arn:aws:logs:{REGION}:1:log-group:/ecs/web", "storedBytes": 3 * 1024 ** 3, "creationTime": 1700000000000},
                {"logGroupName": "/eks/prod", "arn": f"arn:aws:logs:{REGION}:1:log-group:/eks/prod", "storedBytes": 1024 ** 2, "retentionInDays": 30},
            ]}],
        }),
    }


def _raise(error):
    raise error


def _ec2_ops(*, nat_state="available", extra_instances=()):
    """The VPC fixture: one network with a public and a private subnet, an IGW, a NAT, a security group
    open to the world, one to the web only, an unattached address, a running and a stopped instance."""
    sg_open = {"GroupId": "sg-open", "GroupName": "launch-wizard", "VpcId": "vpc-1", "Description": "ssh",
               "IpPermissions": [{"IpProtocol": "tcp", "FromPort": 22, "ToPort": 22, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}],
               "IpPermissionsEgress": [{"IpProtocol": "-1", "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}]}
    sg_web = {"GroupId": "sg-web", "GroupName": "alb", "VpcId": "vpc-1", "Description": "alb", "Tags": [{"Key": "Name", "Value": "alb"}],
              "IpPermissions": [{"IpProtocol": "tcp", "FromPort": 443, "ToPort": 443, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]},
                                {"IpProtocol": "tcp", "FromPort": 80, "ToPort": 80, "Ipv6Ranges": [{"CidrIpv6": "::/0"}]}],
              "IpPermissionsEgress": []}
    sg_app = {"GroupId": "sg-app", "GroupName": "app", "VpcId": "vpc-1", "Description": "app", "Tags": [{"Key": "Name", "Value": "app"}],
              "IpPermissions": [{"IpProtocol": "tcp", "FromPort": 8080, "ToPort": 8080, "UserIdGroupPairs": [{"GroupId": "sg-web"}]}],
              "IpPermissionsEgress": []}
    return {
        "describe_vpcs": [{"Vpcs": [{"VpcId": "vpc-1", "CidrBlock": "10.0.0.0/16", "State": "available", "IsDefault": False,
                                     "InstanceTenancy": "default", "Tags": [{"Key": "Name", "Value": "prod"}, {"Key": "launchpad:infra", "Value": "0193-infra"}]},
                                    {"VpcId": "vpc-default", "CidrBlock": "172.31.0.0/16", "State": "available", "IsDefault": True}]}],
        "describe_subnets": [{"Subnets": [
            {"SubnetId": "subnet-pub", "VpcId": "vpc-1", "CidrBlock": "10.0.0.0/24", "AvailabilityZone": f"{REGION}a", "State": "available",
             "AvailableIpAddressCount": 250, "MapPublicIpOnLaunch": True, "Tags": [{"Key": "Name", "Value": "public-a"}]},
            {"SubnetId": "subnet-priv", "VpcId": "vpc-1", "CidrBlock": "10.0.1.0/24", "AvailabilityZone": f"{REGION}b", "State": "available",
             "AvailableIpAddressCount": 240, "Tags": [{"Key": "Name", "Value": "private-b"}]},
            {"SubnetId": "subnet-default", "VpcId": "vpc-default", "CidrBlock": "172.31.0.0/20", "AvailabilityZone": f"{REGION}a",
             "State": "available", "AvailableIpAddressCount": 4000},
        ]}],
        "describe_route_tables": [{"RouteTables": [
            {"RouteTableId": "rtb-pub", "VpcId": "vpc-1", "Associations": [{"SubnetId": "subnet-pub"}],
             "Routes": [{"DestinationCidrBlock": "10.0.0.0/16", "GatewayId": "local", "State": "active"},
                        {"DestinationCidrBlock": "0.0.0.0/0", "GatewayId": "igw-1", "State": "active"}]},
            {"RouteTableId": "rtb-main", "VpcId": "vpc-1", "Associations": [{"Main": True}],
             "Routes": [{"DestinationCidrBlock": "10.0.0.0/16", "GatewayId": "local", "State": "active"},
                        {"DestinationCidrBlock": "0.0.0.0/0", "NatGatewayId": "nat-1", "State": "active"}]},
            {"RouteTableId": "rtb-default", "VpcId": "vpc-default", "Associations": [{"Main": True}],
             "Routes": [{"DestinationCidrBlock": "0.0.0.0/0", "GatewayId": "igw-default", "State": "active"}]},
        ]}],
        "describe_flow_logs": [{"FlowLogs": [{"ResourceId": "vpc-1", "LogDestinationType": "cloud-watch-logs"}]}],
        "describe_internet_gateways": [{"InternetGateways": [{"InternetGatewayId": "igw-1", "Attachments": [{"VpcId": "vpc-1", "State": "available"}]},
                                                               {"InternetGatewayId": "igw-default", "Attachments": [{"VpcId": "vpc-default", "State": "available"}]}]}],
        "describe_nat_gateways": [{"NatGateways": [{"NatGatewayId": "nat-1", "VpcId": "vpc-1", "SubnetId": "subnet-pub", "State": nat_state,
                                                    "ConnectivityType": "public", "CreateTime": NOW,
                                                    "NatGatewayAddresses": [{"PublicIp": "52.1.2.3", "AllocationId": "eipalloc-nat"}],
                                                    "Tags": [{"Key": "Name", "Value": "nat-a"}]}]}],
        "describe_vpc_endpoints": [{"VpcEndpoints": [{"VpcEndpointId": "vpce-1", "VpcId": "vpc-1", "VpcEndpointType": "Interface",
                                                      "ServiceName": f"com.amazonaws.{REGION}.ecr.api", "State": "available",
                                                      "SubnetIds": ["subnet-priv"], "Groups": [{"GroupId": "sg-app"}], "CreationTimestamp": NOW}]}],
        "describe_vpc_peering_connections": [{"VpcPeeringConnections": []}],
        "describe_transit_gateway_attachments": [{"TransitGatewayAttachments": []}],
        "describe_security_groups": [{"SecurityGroups": [sg_open, sg_web, sg_app]}],
        "describe_network_acls": [{"NetworkAcls": [{"NetworkAclId": "acl-1", "VpcId": "vpc-1", "IsDefault": True,
                                                    "Associations": [{"SubnetId": "subnet-pub"}, {"SubnetId": "subnet-priv"}],
                                                    "Entries": [{"RuleNumber": 100, "Egress": False, "Protocol": "-1", "RuleAction": "allow", "CidrBlock": "0.0.0.0/0"}]}]}],
        "describe_addresses": {"Addresses": [
            {"AllocationId": "eipalloc-nat", "PublicIp": "52.1.2.3", "AssociationId": "a", "NetworkInterfaceId": "eni-nat",
             "Tags": [{"Key": "Name", "Value": "nat-a"}]},
            {"AllocationId": "eipalloc-loose", "PublicIp": "18.1.2.3"},
        ]},
        "describe_instances": [{"Reservations": [{"Instances": [
            {"InstanceId": "i-run", "InstanceType": "m6i.large", "State": {"Name": "running"}, "VpcId": "vpc-1", "SubnetId": "subnet-priv",
             "PrivateIpAddress": "10.0.1.5", "Placement": {"AvailabilityZone": f"{REGION}b"}, "LaunchTime": NOW,
             "SecurityGroups": [{"GroupId": "sg-app"}], "IamInstanceProfile": {"Arn": "arn:aws:iam::1:instance-profile/worker"},
             "BlockDeviceMappings": [{"Ebs": {"VolumeId": "vol-run"}}], "Tags": [{"Key": "Name", "Value": "worker"}]},
            {"InstanceId": "i-stopped", "InstanceType": "t3.large", "State": {"Name": "stopped"}, "VpcId": "vpc-default", "SubnetId": "subnet-default",
             "PrivateIpAddress": "172.31.1.9", "PublicIpAddress": "3.3.3.3", "Placement": {"AvailabilityZone": f"{REGION}a"}, "LaunchTime": NOW,
             "SecurityGroups": [{"GroupId": "sg-open"}], "BlockDeviceMappings": [{"Ebs": {"VolumeId": "vol-stopped"}}]},
            *extra_instances,
        ]}]}],
        "describe_volumes": [{"Volumes": [
            {"VolumeId": "vol-run", "Size": 50, "VolumeType": "gp3", "State": "in-use", "Encrypted": True, "AvailabilityZone": f"{REGION}b",
             "Attachments": [{"InstanceId": "i-run", "Device": "/dev/xvda"}], "CreateTime": NOW, "Tags": [{"Key": "Name", "Value": "worker-root"}]},
            {"VolumeId": "vol-loose", "Size": 200, "VolumeType": "gp2", "State": "available", "Encrypted": False, "AvailabilityZone": f"{REGION}a",
             "Attachments": [], "CreateTime": NOW},
        ]}],
        "describe_snapshots": [{"Snapshots": [{"SnapshotId": "snap-1", "VolumeSize": 50, "State": "completed", "Encrypted": True},
                                              {"SnapshotId": "snap-2", "VolumeSize": 200, "State": "completed", "Encrypted": False}]}],
    }


def _infra():
    return types.SimpleNamespace(id="0193-infra", code="123456789012", region=REGION)


def test_happy_path_normalises_every_service(monkeypatch):
    port = _port(_happy_clients(), monkeypatch)
    inventory = port.discover(_infra(), CREDS, d.DiscoveryScope(regions=(REGION,), categories=CORE))

    assert inventory.partial is False and inventory.simulated is False
    assert inventory.regions_scanned == (REGION,) and inventory.account_id == "123456789012"
    assert inventory.summary() == {d.KUBERNETES: 2, d.CONTAINERS: 1, d.DATABASES: 3, d.LOAD_BALANCERS: 1}
    for section in inventory.sections:
        assert {a.status for a in section.access} == {d.ACCESS_OK}

    k8s = {i.name: i for i in inventory.section(d.KUBERNETES).items}
    assert k8s["prod"].launchpad_managed is False and k8s["prod"].version == "1.31"
    assert k8s["prod"].counts == {"node_groups": 2, "nodes": 4, "fargate_profiles": 1}
    assert k8s["prod"].created_at == "2025-03-01T12:00:00+00:00"
    assert k8s["prod"].console_url == f"https://{REGION}.console.aws.amazon.com/eks/home?region={REGION}#/clusters/prod"
    assert k8s["lp-infra"].launchpad_managed is True and k8s["lp-infra"].launchpad_infra_id == "0193-infra"
    assert k8s["lp-infra"].attributes["mode"] == "auto" and k8s["lp-infra"].est_monthly_usd == 73.0

    ecs = inventory.section(d.CONTAINERS).items[0]
    assert ecs.launchpad_managed is True and ecs.counts["tasks"] == 3 and ecs.est_monthly_usd == 27.0

    dbs = {i.name: i for i in inventory.section(d.DATABASES).items}
    assert dbs["orders"].attributes["engine"] == "postgres" and dbs["orders"].attributes["instance_class"] == "db.t4g.micro"
    assert set(dbs["orders"].flags) == {d.FLAG_NO_BACKUPS, d.FLAG_UNTAGGED}  # encryption and Multi-AZ unknown in this fixture
    assert dbs["orders"].est_monthly_usd == 13.8 and dbs["orders"].launchpad_managed is False
    assert dbs["docs"].kind == "rds:cluster" and dbs["docs"].counts == {"members": 2} and dbs["docs"].launchpad_managed
    assert dbs["sessions"].counts == {"nodes": 2} and dbs["sessions"].est_monthly_usd == 22.8
    for item in dbs.values():
        assert not any(k in item.attributes for k in ("Endpoint", "MasterUsername", "AuthTokenEnabled", "dns_name"))

    lb = inventory.section(d.LOAD_BALANCERS).items[0]
    assert lb.launchpad_managed and lb.attributes["scheme"] == "internet-facing" and lb.est_monthly_usd == 16.4
    assert lb.counts == {"listeners": 1, "target_groups": 1, "targets": 2, "healthy_targets": 1}
    assert lb.details["listeners"][0]["port"] == 443 and lb.flags == (d.FLAG_INTERNET_FACING,)

    assert all(op.startswith(("list_", "describe_")) for op in _Client.calls), _Client.calls


def test_full_scope_reads_every_category_with_only_list_describe_get_calls(monkeypatch):
    port = _port(_happy_clients(), monkeypatch)
    inventory = port.discover(_infra(), CREDS, d.DiscoveryScope(regions=(REGION,)))

    assert inventory.partial is False
    assert [s.category for s in inventory.sections] == list(d.CATEGORIES)
    assert all(op.startswith(("list_", "describe_", "get_")) for op in _Client.calls), _Client.calls
    summary = inventory.summary()
    assert summary[d.NETWORKS] == 18 and summary[d.COMPUTE] == 3 and summary[d.STORAGE] == 5
    assert summary[d.REGISTRIES] == 1 and summary[d.DNS] == 1 and summary[d.CDN] == 1 and summary[d.IDENTITY] == 2
    assert summary[d.OBSERVABILITY] == 3
    # global services are read once, under region "global"; regional ones per region
    assert [a.region for a in inventory.section(d.DNS).access] == [d.GLOBAL]
    assert sorted((a.region, a.service) for a in inventory.section(d.STORAGE).access) == [(d.GLOBAL, "s3"), (REGION, "ec2")]
    assert d.Inventory.from_dict(inventory.to_dict()) == inventory


def test_networks_link_rows_classify_subnets_and_raise_flags(monkeypatch):
    port = _port(_happy_clients(), monkeypatch)
    inventory = port.discover(_infra(), CREDS, d.DiscoveryScope(regions=(REGION,), categories=(d.NETWORKS, d.COMPUTE)))
    rows = {i.id: i for i in inventory.section(d.NETWORKS).items}

    prod = rows["vpc-1"]
    assert prod.name == "prod" and prod.launchpad_managed and prod.counts == {"subnets": 2, "public_subnets": 1, "flow_logs": 1}
    assert prod.attributes["cidr"] == "10.0.0.0/16" and prod.attributes["flow_logs"] == "cloud-watch-logs" and prod.flags == ()
    default = rows["vpc-default"]
    assert default.attributes["default"] == "yes" and set(default.flags) == {d.FLAG_NO_FLOW_LOGS, d.FLAG_UNTAGGED}

    # a subnet is public when its route table (or the VPC's main one) routes 0.0.0.0/0 to an internet gateway
    assert rows["subnet-pub"].attributes["exposure"] == "public" and d.FLAG_PUBLIC_SUBNET in rows["subnet-pub"].flags
    assert rows["subnet-priv"].attributes["exposure"] == "private" and d.FLAG_PUBLIC_SUBNET not in rows["subnet-priv"].flags
    assert rows["subnet-default"].attributes["exposure"] == "public"  # via the main route table
    assert rows["subnet-priv"].relations == {d.REL_NETWORK: ("vpc-1",)} and rows["subnet-priv"].counts == {"free_ips": 240}
    assert rows["rtb-main"].status == "main" and rows["rtb-main"].details["routes"][1]["target"] == "nat-1"

    assert rows["sg-open"].flags == (d.FLAG_OPEN_TO_WORLD, d.FLAG_UNTAGGED) and rows["sg-open"].status == "open to the world"
    assert rows["sg-open"].details["inbound"] == [{"protocol": "tcp", "ports": "22", "source": "0.0.0.0/0"}]
    assert rows["sg-web"].flags == (d.FLAG_OPEN_WEB,) and rows["sg-web"].status == "web only"
    assert rows["sg-app"].flags == () and rows["sg-app"].details["inbound"][0]["source"] == "sg-web"

    assert rows["nat-1"].est_monthly_usd == 32.4 and rows["nat-1"].relations[d.REL_SUBNET] == ("subnet-pub",)
    assert d.FLAG_IDLE_NAT not in rows["nat-1"].flags  # i-run sits in vpc-1
    assert rows["eipalloc-loose"].flags == (d.FLAG_UNATTACHED_IP, d.FLAG_UNTAGGED) and rows["eipalloc-loose"].est_monthly_usd == 3.6
    assert rows["eipalloc-nat"].status == "attached" and rows["eipalloc-nat"].flags == ()
    assert rows["vpce-1"].est_monthly_usd == 7.2 and rows["vpce-1"].relations[d.REL_FIREWALL] == ("sg-app",)
    assert rows["igw-1"].relations == {d.REL_NETWORK: ("vpc-1",)}
    assert rows["acl-1"].details["entries"][0]["action"] == "allow"

    compute = {i.id: i for i in inventory.section(d.COMPUTE).items}
    assert compute["i-run"].relations == {d.REL_NETWORK: ("vpc-1",), d.REL_SUBNET: ("subnet-priv",), d.REL_FIREWALL: ("sg-app",)}
    assert compute["i-run"].attributes["instance_profile"] == "worker" and compute["i-run"].est_monthly_usd == 70.08
    assert compute["i-run"].attributes["internal_ip"] == "10.0.1.5" and "private_ip" not in compute["i-run"].attributes
    assert set(compute["i-stopped"].flags) == {d.FLAG_STOPPED_WITH_VOLUMES, d.FLAG_UNTAGGED} and compute["i-stopped"].est_monthly_usd == 0.0
    asg = compute[f"arn:aws:autoscaling:{REGION}:1:asg/workers"]
    assert asg.counts["desired"] == 2 and asg.relations[d.REL_SUBNET] == ("subnet-priv", "subnet-priv2")


def test_nat_gateway_with_no_workload_in_its_network_is_flagged_idle(monkeypatch):
    clients = _happy_clients()
    ops = _ec2_ops()
    ops["describe_instances"] = [{"Reservations": []}]
    clients["ec2"] = _Client(ops)
    clients["eks"] = _Client({"list_clusters": [{"clusters": []}]})
    clients["ecs"] = _Client({"list_clusters": [{"clusterArns": []}]})
    clients["rds"] = _Client({"describe_db_instances": [{"DBInstances": []}], "describe_db_clusters": [{"DBClusters": []}]})
    clients["elasticache"] = _Client({"describe_replication_groups": [{"ReplicationGroups": []}]})
    clients["elbv2"] = _Client({"describe_load_balancers": [{"LoadBalancers": []}]})
    port = _port(clients, monkeypatch)
    inventory = port.discover(_infra(), CREDS, d.DiscoveryScope(regions=(REGION,)))
    nat = next(i for i in inventory.section(d.NETWORKS).items if i.kind == "ec2:natgateway")
    assert d.FLAG_IDLE_NAT in nat.flags
    found = findings.build_findings(inventory)
    idle = next(f for f in found if f.flag == d.FLAG_IDLE_NAT)
    assert idle.group == "cost" and idle.severity == "medium" and idle.est_monthly_usd == 32.4

    # when a workload section could not be read, the heuristic stays quiet rather than guessing
    clients["eks"] = _Client({"list_clusters": _denied("ListClusters")})
    inventory = _port(clients, monkeypatch).discover(_infra(), CREDS, d.DiscoveryScope(regions=(REGION,)))
    nat = next(i for i in inventory.section(d.NETWORKS).items if i.kind == "ec2:natgateway")
    assert d.FLAG_IDLE_NAT not in nat.flags


def test_storage_reads_bucket_metadata_only_and_flags_public_buckets(monkeypatch):
    port = _port(_happy_clients(), monkeypatch)
    inventory = port.discover(_infra(), CREDS, d.DiscoveryScope(regions=(REGION,), categories=(d.STORAGE,)))
    rows = {i.name: i for i in inventory.section(d.STORAGE).items}
    tidy = rows["tidy"]
    assert tidy.region == REGION and tidy.launchpad_managed and tidy.status == "private" and tidy.flags == ()
    assert tidy.attributes == {"public_access_block": "all four on", "bucket_policy": "not public", "versioning": "Enabled", "encryption": "aws:kms"}
    site = rows["open-site"]
    assert site.region == "us-east-1" and site.status == "public"
    assert set(site.flags) == {d.FLAG_PUBLIC_BUCKET, d.FLAG_UNENCRYPTED, d.FLAG_NO_VERSIONING, d.FLAG_UNTAGGED}
    assert not any(op.startswith(("list_objects", "get_object")) for op in _Client.calls)
    loose = rows["vol-loose"]
    assert set(loose.flags) == {d.FLAG_UNATTACHED_VOLUME, d.FLAG_UNENCRYPTED, d.FLAG_UNTAGGED} and loose.est_monthly_usd == 20.0
    assert rows["worker-root"].relations == {d.REL_PARENT: ("i-run",)}
    snapshots = rows["EBS snapshots (2)"]
    assert snapshots.counts == {"snapshots": 2, "gib": 250, "unencrypted": 1} and snapshots.est_monthly_usd == 12.5


def test_global_services_and_eol_hints(monkeypatch):
    clients = _happy_clients()
    clients["eks"] = _Client({
        "list_clusters": [{"clusters": ["old"]}],
        "describe_cluster": lambda name: {"cluster": {"name": name, "arn": "arn:eks:old", "status": "ACTIVE", "version": "1.29", "tags": {},
                                                      "resourcesVpcConfig": {"vpcId": "vpc-1", "subnetIds": ["subnet-priv"], "endpointPublicAccess": True,
                                                                             "publicAccessCidrs": ["0.0.0.0/0"], "clusterSecurityGroupId": "sg-app"}}},
        "list_nodegroups": [{"nodegroups": []}], "list_fargate_profiles": [{"fargateProfileNames": []}],
    })
    port = _port(clients, monkeypatch)
    inventory = port.discover(_infra(), CREDS, d.DiscoveryScope(
        regions=(REGION,), categories=(d.KUBERNETES, d.REGISTRIES, d.DNS, d.CDN, d.IDENTITY, d.OBSERVABILITY)))
    [cluster] = inventory.section(d.KUBERNETES).items
    assert d.FLAG_EOL_VERSION in cluster.flags and d.FLAG_INTERNET_FACING in cluster.flags and d.FLAG_UNTAGGED in cluster.flags
    assert cluster.attributes["support_ends"] == "2025-03-23" and cluster.attributes["endpoint_access"] == "public"
    assert cluster.relations[d.REL_NETWORK] == ("vpc-1",)
    [repo] = inventory.section(d.REGISTRIES).items
    assert repo.counts == {"images": 2} and repo.attributes["tag_mutability"] == "immutable" and repo.status == "scan on push"
    [zone] = inventory.section(d.DNS).items
    assert zone.id == "Z1" and zone.name == "example.com" and zone.counts == {"records": 12} and zone.region == d.GLOBAL
    [dist] = inventory.section(d.CDN).items
    assert dist.name == "www.example.com" and dist.status == "deployed" and dist.details["origins"][0]["domain"] == "web-1.elb.amazonaws.com"
    identity = {i.kind: i for i in inventory.section(d.IDENTITY).items}
    assert identity["iam:account"].counts["roles"] == 12 and identity["iam:account"].status == "mfa on root"
    assert identity["iam:role"].launchpad_managed and identity["iam:role"].attributes["trust"] == "web identity"
    assert identity["iam:role"].counts == {"attached_policies": 1, "inline_policies": 0}
    obs = {i.name: i for i in inventory.section(d.OBSERVABILITY).items}
    assert obs["cpu"].status == "alarm" and obs["/ecs/web"].flags == (d.FLAG_NO_RETENTION,) and obs["/ecs/web"].est_monthly_usd == 0.09
    assert obs["/eks/prod"].status == "30 day retention" and obs["/eks/prod"].flags == ()


def test_missing_launchpad_role_is_not_an_error(monkeypatch):
    clients = _happy_clients()
    clients["iam"] = _Client({
        "get_account_summary": {"SummaryMap": {"Roles": 3}},
        "get_role": ClientError({"Error": {"Code": "NoSuchEntity", "Message": "nope"}}, "GetRole"),
    })
    port = _port(clients, monkeypatch)
    inventory = port.discover(_infra(), CREDS, d.DiscoveryScope(regions=(REGION,), categories=(d.IDENTITY,)))
    assert [a.status for a in inventory.section(d.IDENTITY).access] == [d.ACCESS_OK]
    assert [i.kind for i in inventory.section(d.IDENTITY).items] == ["iam:account"]


def test_one_denied_service_inside_a_category_is_reported_per_service(monkeypatch):
    clients = _happy_clients()
    clients["autoscaling"] = _Client({"describe_auto_scaling_groups": _denied("DescribeAutoScalingGroups")})
    port = _port(clients, monkeypatch)
    inventory = port.discover(_infra(), CREDS, d.DiscoveryScope(regions=(REGION,), categories=(d.COMPUTE,)))
    compute = inventory.section(d.COMPUTE)
    by_service = {a.service: a for a in compute.access}
    assert by_service["ec2"].status == d.ACCESS_OK and by_service["autoscaling"].status == d.ACCESS_DENIED
    assert by_service["autoscaling"].actions == SERVICE_ACTIONS[(d.COMPUTE, "autoscaling")]
    assert compute.denied and len(compute.items) == 2 and inventory.partial


def test_load_balancer_without_healthy_targets_is_flagged(monkeypatch):
    clients = _happy_clients()
    clients["elbv2"]._ops["describe_target_health"] = {"TargetHealthDescriptions": [{"TargetHealth": {"State": "unhealthy"}}]}
    port = _port(clients, monkeypatch)
    [lb] = port.discover(_infra(), CREDS, d.DiscoveryScope(regions=(REGION,), categories=(d.LOAD_BALANCERS,))).section(d.LOAD_BALANCERS).items
    assert d.FLAG_NO_HEALTHY_TARGETS in lb.flags and lb.counts["healthy_targets"] == 0
    clients["elbv2"]._ops["describe_listeners"] = _denied("DescribeListeners")
    [lb] = _port(clients, monkeypatch).discover(_infra(), CREDS, d.DiscoveryScope(regions=(REGION,), categories=(d.LOAD_BALANCERS,))).section(d.LOAD_BALANCERS).items
    assert lb.access == d.ITEM_ACCESS_LIMITED and d.FLAG_NO_HEALTHY_TARGETS not in lb.flags


def test_every_discovery_read_is_granted_by_the_base_policy():
    """Every action the port can issue is covered by a base statement of policy.json (a wildcard
    such as ec2:* counts), so the Refresh policy flow delivers discovery to every compute type."""
    from fnmatch import fnmatchcase

    policy = json.loads((Path(__file__).resolve().parents[1] / "cloud_providers" / "aws" / "iam_policy" / "policy.json").read_text())
    granted = []
    for statement in policy["statements"]:
        if statement.get("Effect") != "Allow":
            continue
        actions = statement["Action"]
        granted.extend([actions] if isinstance(actions, str) else actions)
    missing = [a for a in AwsDiscoveryPort().required_actions() if not any(fnmatchcase(a, g) for g in granted)]
    # EKS reads land with policy v15 (#451); autoscaling and cloudwatch alarms with v16.
    assert set(missing) <= {
        "eks:ListClusters", "eks:DescribeCluster", "eks:ListNodegroups", "eks:DescribeNodegroup", "eks:ListFargateProfiles",
        "autoscaling:DescribeAutoScalingGroups", "cloudwatch:DescribeAlarms",
    }, missing


def test_denied_service_is_section_data_and_the_others_still_fill(monkeypatch):
    clients = _happy_clients()
    clients["rds"] = _Client({"describe_db_instances": _denied("DescribeDBInstances"),
                              "describe_db_clusters": _denied("DescribeDBClusters")})
    clients["elbv2"] = _Client({"describe_load_balancers": ClientError(
        {"Error": {"Code": "Throttling", "Message": "slow down"}}, "DescribeLoadBalancers")})
    port = _port(clients, monkeypatch)
    inventory = port.discover(_infra(), CREDS, d.DiscoveryScope(regions=(REGION,), categories=CORE))

    assert inventory.partial is True
    databases = inventory.section(d.DATABASES)
    rds = next(a for a in databases.access if a.service == "rds")
    assert len(databases.items) == 1 and databases.denied  # ElastiCache still fills
    assert rds.actions == SERVICE_ACTIONS[(d.DATABASES, "rds")] and "AccessDeniedException" in rds.message
    assert set(rds.actions) <= set(ACTIONS[d.DATABASES])
    lbs = inventory.section(d.LOAD_BALANCERS)
    assert lbs.access[0].status == d.ACCESS_ERROR and "Throttling" in lbs.access[0].message
    assert inventory.summary()[d.KUBERNETES] == 2 and inventory.summary()[d.CONTAINERS] == 1


def test_cluster_whose_describe_is_denied_stays_listed_as_limited(monkeypatch):
    clients = _happy_clients()
    clients["eks"] = _Client({"list_clusters": [{"clusters": ["prod"]}], "describe_cluster": _denied("DescribeCluster")})
    port = _port(clients, monkeypatch)
    inventory = port.discover(_infra(), CREDS, d.DiscoveryScope(regions=(REGION,), categories=(d.KUBERNETES,)))
    [cluster] = inventory.section(d.KUBERNETES).items
    assert cluster.access == d.ITEM_ACCESS_LIMITED and cluster.status is None and cluster.name == "prod"
    assert inventory.section(d.KUBERNETES).access[0].status == d.ACCESS_OK
    assert inventory.sections == (inventory.section(d.KUBERNETES),)


def test_scans_each_requested_region_and_nothing_else(monkeypatch):
    seen = []
    clients = _happy_clients()
    port = _port(clients, monkeypatch)
    monkeypatch.setattr(port, "_session", lambda credentials, region: seen.append(region) or region)
    inventory = port.discover(_infra(), CREDS, d.DiscoveryScope(regions=("us-east-2", "eu-west-1"), categories=(d.CONTAINERS,)))
    assert sorted(seen) == ["eu-west-1", "us-east-2"]
    assert [a.region for a in inventory.section(d.CONTAINERS).access] == ["us-east-2", "eu-west-1"]
    assert {i.region for i in inventory.section(d.CONTAINERS).items} == {"us-east-2", "eu-west-1"}


def test_row_cap_truncates_a_section(monkeypatch):
    clients = _happy_clients()
    clients["ecs"] = _Client({
        "list_clusters": [{"clusterArns": [f"arn:aws:ecs:{REGION}:1:cluster/c{i}" for i in range(5)]}],
        "describe_clusters": lambda clusters, include: {"clusters": [
            {"clusterArn": arn, "clusterName": arn.rsplit("/", 1)[-1], "status": "ACTIVE", "tags": []} for arn in clusters
        ]},
    })
    port = _port(clients, monkeypatch)
    scope = d.DiscoveryScope(regions=(REGION,), categories=(d.CONTAINERS,), max_items_per_section=2)
    section = port.discover(_infra(), CREDS, scope).section(d.CONTAINERS)
    assert len(section.items) == 2 and section.truncated is True


def test_exhausted_time_budget_marks_sections_timed_out(monkeypatch):
    import threading

    clients = _happy_clients()
    port = _port(clients, monkeypatch)
    gate = threading.Event()
    monkeypatch.setattr(port, "_read_eks", lambda session, region, scope: gate.wait(2) and [])
    scope = d.DiscoveryScope(regions=(REGION,), categories=(d.KUBERNETES, d.CONTAINERS), timeout_seconds=0.2)
    inventory = port.discover(_infra(), CREDS, scope)
    gate.set()
    assert inventory.section(d.KUBERNETES).access[0].status == d.ACCESS_TIMEOUT
    assert inventory.section(d.CONTAINERS).access[0].status == d.ACCESS_OK and inventory.partial


def test_required_actions_are_read_only_and_cover_every_section():
    port = AwsDiscoveryPort()
    actions = port.required_actions()
    assert actions and all(a.split(":")[1].startswith(("List", "Describe", "Get")) for a in actions)
    for category in d.CATEGORIES:
        assert port.actions_for(category) and set(port.actions_for(category)) <= set(actions)
    assert set(port.section_labels()) == set(d.CATEGORIES) and port.supported_categories() == d.CATEGORIES


@pytest.mark.django_db
def test_demo_inventory_never_touches_boto(monkeypatch):
    from api.tests.org_authz_support import make_infra, make_org

    monkeypatch.setattr("boto3.Session", lambda *a, **k: (_ for _ in ()).throw(AssertionError("boto3 used in demo")))
    infra = make_infra(organization=make_org(), is_mock=True, region=REGION)
    inventory = AwsDiscoveryPort().demo_inventory(infra, d.DiscoveryScope(regions=(REGION,)))
    assert inventory.simulated and inventory.partial is False and sum(inventory.summary().values()) >= 50
    assert d.Inventory.from_dict(inventory.to_dict()) == inventory
    assert all(len(inventory.section(c).items) >= 1 for c in d.CATEGORIES)
