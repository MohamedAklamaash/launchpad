"""AWS DiscoveryPort: networks (VPC), compute (EC2, Auto Scaling), EKS, ECS, databases (RDS,
DocumentDB, ElastiCache), ELBv2, storage (S3 metadata, EBS), ECR, Route53, CloudFront, IAM (the
Launchpad role only) and CloudWatch, list/describe/get only, per region (global services once),
with every denied read reported as data per service. Nothing here reads an object, a secret, a
kubeconfig, a task definition's environment or a database credential."""
from __future__ import annotations

import hashlib
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, wait
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import replace
from datetime import UTC, date, datetime
from urllib.parse import quote

from api.cloud_providers import discovery as d
from api.cloud_providers.aws.teardown import catalog as teardown_catalog
from api.cloud_providers.discovery import (
    ACCESS_DENIED,
    ACCESS_ERROR,
    ACCESS_OK,
    ACCESS_TIMEOUT,
    CDN,
    COMPUTE,
    CONTAINERS,
    DATABASES,
    DNS,
    GLOBAL,
    IDENTITY,
    ITEM_ACCESS_LIMITED,
    KUBERNETES,
    LOAD_BALANCERS,
    NETWORKS,
    OBSERVABILITY,
    REGISTRIES,
    STORAGE,
    DiscoveryPort,
    DiscoveryScope,
    Inventory,
    InventoryItem,
    Section,
    SectionAccess,
    build_inventory,
    clean_tags,
)
from shared import tag_contract

logger = logging.getLogger(__name__)

SECTION_LABELS = {
    NETWORKS: "Networks (VPC)",
    COMPUTE: "Compute (EC2)",
    KUBERNETES: "Kubernetes clusters (EKS)",
    CONTAINERS: "Containers (ECS)",
    DATABASES: "Databases (RDS, DocumentDB, ElastiCache)",
    LOAD_BALANCERS: "Load balancers (ELBv2)",
    STORAGE: "Storage (S3, EBS)",
    REGISTRIES: "Registries (ECR)",
    DNS: "DNS (Route53)",
    CDN: "CDN (CloudFront)",
    IDENTITY: "Identity (IAM)",
    OBSERVABILITY: "Observability (CloudWatch)",
}

# Every call the port can make, per section and AWS service. These are the grants policy.json
# carries for discovery and what the dashboard lists under "Launchpad needs read access to...".
SERVICE_ACTIONS = {
    (NETWORKS, "ec2"): (
        "ec2:DescribeVpcs", "ec2:DescribeSubnets", "ec2:DescribeRouteTables", "ec2:DescribeInternetGateways",
        "ec2:DescribeNatGateways", "ec2:DescribeVpcEndpoints", "ec2:DescribeVpcPeeringConnections",
        "ec2:DescribeTransitGatewayAttachments", "ec2:DescribeSecurityGroups", "ec2:DescribeNetworkAcls",
        "ec2:DescribeFlowLogs", "ec2:DescribeAddresses",
    ),
    (COMPUTE, "ec2"): ("ec2:DescribeInstances",),
    (COMPUTE, "autoscaling"): ("autoscaling:DescribeAutoScalingGroups",),
    (KUBERNETES, "eks"): (
        "eks:ListClusters", "eks:DescribeCluster", "eks:ListNodegroups", "eks:DescribeNodegroup",
        "eks:ListFargateProfiles",
    ),
    (CONTAINERS, "ecs"): ("ecs:ListClusters", "ecs:DescribeClusters"),
    (DATABASES, "rds"): ("rds:DescribeDBInstances", "rds:DescribeDBClusters"),
    (DATABASES, "elasticache"): ("elasticache:DescribeReplicationGroups", "elasticache:DescribeCacheClusters"),
    (LOAD_BALANCERS, "elasticloadbalancing"): (
        "elasticloadbalancing:DescribeLoadBalancers", "elasticloadbalancing:DescribeTags",
        "elasticloadbalancing:DescribeListeners", "elasticloadbalancing:DescribeTargetGroups",
        "elasticloadbalancing:DescribeTargetHealth",
    ),
    (STORAGE, "s3"): (
        "s3:ListAllMyBuckets", "s3:GetBucketLocation", "s3:GetBucketPublicAccessBlock", "s3:GetBucketPolicyStatus",
        "s3:GetBucketVersioning", "s3:GetEncryptionConfiguration", "s3:GetBucketTagging",
    ),
    (STORAGE, "ec2"): ("ec2:DescribeVolumes", "ec2:DescribeSnapshots"),
    (REGISTRIES, "ecr"): ("ecr:DescribeRepositories", "ecr:ListImages", "ecr:ListTagsForResource"),
    (DNS, "route53"): ("route53:ListHostedZones",),
    (CDN, "cloudfront"): ("cloudfront:ListDistributions",),
    (IDENTITY, "iam"): (
        "iam:GetRole", "iam:ListAttachedRolePolicies", "iam:ListRolePolicies", "iam:GetAccountSummary",
    ),
    (OBSERVABILITY, "cloudwatch"): ("cloudwatch:DescribeAlarms",),
    (OBSERVABILITY, "logs"): ("logs:DescribeLogGroups",),
}
ACTIONS = {
    category: tuple(a for (c, _s), actions in SERVICE_ACTIONS.items() if c == category for a in actions)
    for category in SECTION_LABELS
}
# Services whose resources have no region: read once per run, reported under region "global".
GLOBAL_SERVICES = {"s3", "route53", "cloudfront", "iam"}

DENIED_CODES = {"AccessDeniedException", "AccessDenied", "UnauthorizedOperation", "UnauthorizedAccess",
                "AuthorizationError", "AccessDeniedError"}
TAG_INFRA_KEY, TAG_MANAGED_KEY = tag_contract.required_keys("aws")
ROLE_NAME = "LaunchpadDeploymentRole"
MAX_WORKERS = 32
# boto3 Sessions are not thread-safe; clients are. One Session per region is shared by every reader of
# that region, so client creation is serialized here (milliseconds) while the reads run in parallel.
_CLIENT_LOCK = threading.Lock()
INNER_WORKERS = 8
DESCRIBE_BATCH = 100
ELB_TAG_BATCH = 20
# Per-resource describe fan-out caps (one call each): keep a region under the request budget.
MAX_BUCKETS_DETAILED = 60
MAX_LBS_DETAILED = 25
MAX_REPOS_COUNTED = 40
MAX_NODEGROUPS_DETAILED = 20

# Approximate us-east-1 on-demand list prices of the resource just existing, per month
# (30 days); flat per-kind prices come from aws/teardown/resources.json (usd_per_day).
EKS_CONTROL_PLANE_MONTHLY = 73.0
ALB_MONTHLY = 16.4
FARGATE_TASK_MONTHLY = 9.0  # 0.25 vCPU / 0.5 GB
DB_CLASS_MONTHLY = {"micro": 13.8, "small": 27.6, "medium": 55.2, "large": 110.0, "xlarge": 220.0}
CACHE_NODE_MONTHLY = {"micro": 11.4, "small": 24.0, "medium": 48.0}
# EC2 on-demand, Linux, per hour, by instance type; unknown types fall back to the size suffix.
INSTANCE_HOURLY = {
    "t2.micro": 0.0116, "t2.small": 0.023, "t2.medium": 0.0464, "t3.nano": 0.0052, "t3.micro": 0.0104,
    "t3.small": 0.0208, "t3.medium": 0.0416, "t3.large": 0.0832, "t3.xlarge": 0.1664, "t3a.medium": 0.0376,
    "t4g.nano": 0.0042, "t4g.micro": 0.0084, "t4g.small": 0.0168, "t4g.medium": 0.0336, "t4g.large": 0.0672,
    "m5.large": 0.096, "m5.xlarge": 0.192, "m5.2xlarge": 0.384, "m6i.large": 0.096, "m6i.xlarge": 0.192,
    "m6g.large": 0.077, "m6g.xlarge": 0.154, "m7g.large": 0.0816, "c5.large": 0.085, "c5.xlarge": 0.17,
    "c6i.large": 0.085, "c6g.large": 0.068, "c7g.large": 0.0725, "r5.large": 0.126, "r6g.large": 0.1008,
}
SIZE_HOURLY = {"nano": 0.005, "micro": 0.01, "small": 0.02, "medium": 0.04, "large": 0.09, "xlarge": 0.18,
               "2xlarge": 0.36, "4xlarge": 0.72}
EBS_GB_MONTHLY = {"gp2": 0.10, "gp3": 0.08, "io1": 0.125, "io2": 0.125, "st1": 0.045, "sc1": 0.015, "standard": 0.05}
SNAPSHOT_GB_MONTHLY = 0.05
LOG_GB_MONTHLY = 0.03
S3_GB_MONTHLY = 0.023

# Versions whose standard support (AWS) has ended or ends within 90 days: end-of-life hints.
# Approximate dates from the AWS release calendars, as of 2026-12. A hint, not a bill.
EKS_STANDARD_SUPPORT_END = {
    "1.27": "2024-07-24", "1.28": "2024-11-26", "1.29": "2025-03-23", "1.30": "2025-07-23", "1.31": "2025-11-26",
    "1.32": "2026-03-23", "1.33": "2026-07-29", "1.34": "2026-11-26", "1.35": "2027-03-01", "1.36": "2027-07-01",
}
RDS_STANDARD_SUPPORT_END = {
    "postgres": {"11": "2024-02-29", "12": "2025-02-28", "13": "2026-02-28", "14": "2027-02-28", "15": "2027-11-30"},
    "aurora-postgresql": {"11": "2024-02-29", "12": "2025-02-28", "13": "2026-02-28", "14": "2027-02-28"},
    "mysql": {"5.7": "2024-02-29", "8.0": "2026-07-31"},
    "aurora-mysql": {"5.7": "2024-10-31"},
    "mariadb": {"10.4": "2024-06-18", "10.5": "2025-04-18", "10.6": "2026-07-18"},
    "docdb": {"3.6": "2025-03-31", "4.0": "2026-03-31"},
}
EOL_SOON_DAYS = 90


def _console(region, path) -> str:
    return f"https://{region}.console.aws.amazon.com/{path}"


def _ec2_console(region, fragment) -> str:
    return _console(region, f"ec2/home?region={region}#{fragment}")


def _vpc_console(region, fragment) -> str:
    return _console(region, f"vpcconsole/home?region={region}#{fragment}")


def _iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC).replace(microsecond=0).isoformat()
    return str(value)


def _tags(raw) -> dict:
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    return {str(t.get("Key", t.get("key"))): str(t.get("Value", t.get("value")))
            for t in (raw or []) if isinstance(t, dict)}


def _managed(tags: dict) -> tuple[bool, str | None]:
    infra_id = tags.get(TAG_INFRA_KEY)
    managed = bool(infra_id) or tags.get(TAG_MANAGED_KEY) == tag_contract.MANAGED_VALUE or tags.get("ManagedBy") == "launchpad"
    return managed, (infra_id or None)


def _name(tags: dict, fallback: str) -> str:
    return tags.get("Name") or fallback


def _untagged(tags: dict) -> bool:
    return not any(not k.startswith("aws:") for k in tags)


def _class_price(table: dict, instance_class: str | None) -> float | None:
    if not instance_class:
        return None
    size = instance_class.rsplit(".", 1)[-1]
    return table.get(size)


def _instance_monthly(instance_type: str | None) -> float | None:
    if not instance_type:
        return None
    hourly = INSTANCE_HOURLY.get(instance_type) or SIZE_HOURLY.get(instance_type.rsplit(".", 1)[-1])
    return round(hourly * 730, 2) if hourly is not None else None


def _kind_monthly(kind: str) -> float | None:
    """The teardown catalog's per-day list price for a flat kind, per 30-day month."""
    for entry in teardown_catalog.kinds():
        if entry.kind == kind:
            return None if entry.usd_per_day is None else round(entry.usd_per_day * 30, 2)
    return None


def _kind_note(kind: str) -> str | None:
    for entry in teardown_catalog.kinds():
        if entry.kind == kind:
            return entry.price_note
    return None


def _support_flags(table: dict, version: str | None, today: date | None = None) -> tuple[tuple, dict]:
    """(flags, attributes) for a version against a standard-support table keyed by major(.minor)."""
    if not version:
        return (), {}
    today = today or datetime.now(UTC).date()
    parts = version.split(".")
    for key in (".".join(parts[:2]), parts[0]):
        end = table.get(key)
        if end:
            ends = date.fromisoformat(end)
            if ends <= today:
                return (d.FLAG_EOL_VERSION,), {"support_ends": end}
            if (ends - today).days <= EOL_SOON_DAYS:
                return (d.FLAG_EOL_SOON,), {"support_ends": end}
            return (), {"support_ends": end}
    return (), {}


def _error_code(error) -> str:
    response = getattr(error, "response", None) or {}
    return str(response.get("Error", {}).get("Code") or type(error).__name__)


class _Denied(Exception):
    pass


class _Timeout(Exception):
    pass


def _call(fn, **kwargs):
    """One AWS call; a denial becomes _Denied so the section can record it as data."""
    from botocore.exceptions import ClientError

    try:
        return fn(**kwargs)
    except ClientError as e:
        if _error_code(e) in DENIED_CODES:
            raise _Denied(_error_code(e)) from e
        raise


def _paginate(client, operation, key, scope, **kwargs):
    """Yield items from a paginated operation, stopping at the scope's row cap."""
    from botocore.exceptions import ClientError

    paginator = client.get_paginator(operation)
    count = 0
    try:
        for page in paginator.paginate(**kwargs):
            for item in page.get(key, []):
                yield item
                count += 1
                if count >= scope.max_items_per_section:
                    return
    except ClientError as e:
        if _error_code(e) in DENIED_CODES:
            raise _Denied(_error_code(e)) from e
        raise


def _parallel(fn, inputs, scope):
    """fn over inputs on a small pool, results in input order; stops handing out work at the
    scope's deadline. Exceptions propagate from the first failing input."""
    inputs = list(inputs)
    if not inputs:
        return []
    with ThreadPoolExecutor(max_workers=min(INNER_WORKERS, len(inputs))) as pool:
        futures = [pool.submit(fn, value) for value in inputs]
        results = []
        for future in futures:
            try:
                results.append(future.result(timeout=max(scope.remaining_seconds(), 0.1)))
            except FutureTimeout as e:
                raise _Timeout("the scope's deadline passed") from e
        return results


def _ports(rule: dict) -> str:
    protocol = str(rule.get("IpProtocol") or "")
    if protocol == "-1":
        return "all"
    start, end = rule.get("FromPort"), rule.get("ToPort")
    if start is None or end is None:
        return "all"
    return str(start) if start == end else f"{start}-{end}"


def _rule_rows(permissions: list) -> list:
    rows = []
    for rule in permissions or []:
        protocol = str(rule.get("IpProtocol") or "")
        protocol = "all" if protocol == "-1" else protocol
        ports = _ports(rule)
        for ip in rule.get("IpRanges") or []:
            rows.append({"protocol": protocol, "ports": ports, "source": str(ip.get("CidrIp"))})
        for ip in rule.get("Ipv6Ranges") or []:
            rows.append({"protocol": protocol, "ports": ports, "source": str(ip.get("CidrIpv6"))})
        for group in rule.get("UserIdGroupPairs") or []:
            rows.append({"protocol": protocol, "ports": ports, "source": str(group.get("GroupId"))})
        for prefix in rule.get("PrefixListIds") or []:
            rows.append({"protocol": protocol, "ports": ports, "source": str(prefix.get("PrefixListId"))})
    return rows[:100]


def _open_flags(inbound: list) -> tuple:
    world = [r for r in inbound if r["source"] in ("0.0.0.0/0", "::/0")]
    if not world:
        return ()
    if all(r["ports"] in ("80", "443") and r["protocol"] in ("tcp",) for r in world):
        return (d.FLAG_OPEN_WEB,)
    return (d.FLAG_OPEN_TO_WORLD,)


class AwsDiscoveryPort(DiscoveryPort):
    provider_id = "aws"

    def section_labels(self) -> dict:
        return dict(SECTION_LABELS)

    def supported_categories(self) -> tuple:
        return tuple(SECTION_LABELS)

    def required_actions(self) -> tuple:
        seen = []
        for actions in SERVICE_ACTIONS.values():
            seen.extend(a for a in actions if a not in seen)
        return tuple(seen)

    def actions_for(self, category) -> tuple:
        return ACTIONS.get(category, ())

    # ── real reads ──────────────────────────────────────────────────────────────

    def _session(self, credentials, region):
        import boto3

        return boto3.Session(
            aws_access_key_id=credentials["AWS_ACCESS_KEY_ID"],
            aws_secret_access_key=credentials["AWS_SECRET_ACCESS_KEY"],
            aws_session_token=credentials.get("AWS_SESSION_TOKEN"),
            region_name=region,
        )

    def _client(self, session, service, scope):
        from botocore.config import Config

        with _CLIENT_LOCK:
            return session.client(service, config=Config(
                connect_timeout=5, read_timeout=min(10, max(2, int(scope.remaining_seconds()) or 2)),
                retries={"max_attempts": 2, "mode": "standard"},
            ))

    def _readers(self) -> dict:
        """{(category, service): reader(session, region, scope) -> items}."""
        return {
            (NETWORKS, "ec2"): self._read_networks,
            (COMPUTE, "ec2"): self._read_instances,
            (COMPUTE, "autoscaling"): self._read_autoscaling,
            (KUBERNETES, "eks"): self._read_eks,
            (CONTAINERS, "ecs"): self._read_ecs,
            (DATABASES, "rds"): self._read_rds,
            (DATABASES, "elasticache"): self._read_elasticache,
            (LOAD_BALANCERS, "elasticloadbalancing"): self._read_load_balancers,
            (STORAGE, "s3"): self._read_buckets,
            (STORAGE, "ec2"): self._read_volumes,
            (REGISTRIES, "ecr"): self._read_ecr,
            (DNS, "route53"): self._read_route53,
            (CDN, "cloudfront"): self._read_cloudfront,
            (IDENTITY, "iam"): self._read_iam,
            (OBSERVABILITY, "cloudwatch"): self._read_alarms,
            (OBSERVABILITY, "logs"): self._read_log_groups,
        }

    def discover(self, infra, credentials: dict, scope: DiscoveryScope) -> Inventory:
        readers = self._readers()
        home = scope.regions[0] if scope.regions else "us-east-1"
        tasks = []
        for (category, service), reader in readers.items():
            if category not in scope.categories:
                continue
            if service in GLOBAL_SERVICES:
                tasks.append((category, service, GLOBAL, home, reader))
            else:
                tasks.extend((category, service, region, region, reader) for region in scope.regions)
        results = {}
        sessions = {}
        pool = ThreadPoolExecutor(max_workers=MAX_WORKERS)
        try:
            futures = {}
            for category, service, region, session_region, reader in tasks:
                if session_region not in sessions:
                    sessions[session_region] = self._session(credentials, session_region)
                futures[pool.submit(self._read_section, reader, sessions[session_region], category, service, region, scope)] = (category, service, region)
            done, pending = wait(futures, timeout=max(scope.remaining_seconds(), 0.1))
            for future in done:
                results[futures[future]] = future.result()
            for future in pending:
                category, service, region = futures[future]
                future.cancel()
                results[(category, service, region)] = ([], SectionAccess(
                    category=category, status=ACCESS_TIMEOUT, region=region, service=service,
                    actions=SERVICE_ACTIONS[(category, service)],
                    message=f"Reading {SECTION_LABELS[category]} in {region} took too long.",
                ))
        finally:
            # Never wait for a slow region: the request budget is the deadline, the threads finish on their own.
            pool.shutdown(wait=False, cancel_futures=True)
        sections = []
        for category in scope.categories:
            items, access = [], []
            for key in [k for k in results if k[0] == category]:
                region_items, region_access = results[key]
                items.extend(region_items)
                access.append(region_access)
            access.sort(key=lambda a: (a.region != GLOBAL, scope.regions.index(a.region) if a.region in scope.regions else 0, a.service or ""))
            sections.append(Section(
                category=category, label=SECTION_LABELS[category], items=tuple(items), access=tuple(access),
                truncated=len(items) >= scope.max_items_per_section,
            ))
        sections = self._cross_section_flags(sections)
        return build_inventory(self.provider_id, infra.code, scope, sections, labels=SECTION_LABELS)

    def _read_section(self, reader, session, category, service, region, scope):
        import time

        from botocore.exceptions import BotoCoreError, ClientError

        actions = SERVICE_ACTIONS[(category, service)]
        where = "" if region == GLOBAL else f" in {region}"
        started = time.monotonic()
        try:
            items = reader(session, region, scope)
            logger.debug("discovery: %s/%s in %s: %d rows in %.2fs", category, service, region, len(items), time.monotonic() - started)
            return items, SectionAccess(category=category, status=ACCESS_OK, region=region, service=service)
        except _Denied as e:
            return [], SectionAccess(
                category=category, status=ACCESS_DENIED, region=region, service=service, actions=actions,
                message=f"Your role does not allow Launchpad to list {SECTION_LABELS[category]}{where} ({e}).",
            )
        except _Timeout:
            return [], SectionAccess(
                category=category, status=ACCESS_TIMEOUT, region=region, service=service, actions=actions,
                message=f"Reading {SECTION_LABELS[category]}{where} took too long.",
            )
        except Exception as e:
            if not isinstance(e, ClientError | BotoCoreError):
                logger.exception("discovery: %s/%s in %s failed", category, service, region)
            else:
                logger.warning("discovery: %s/%s in %s failed: %s", category, service, region, _error_code(e))
            return [], SectionAccess(
                category=category, status=ACCESS_ERROR, region=region, service=service, actions=actions,
                message=f"Could not read {SECTION_LABELS[category]}{where} ({_error_code(e)}).",
            )

    def _cross_section_flags(self, sections: list) -> list:
        """Signals that need more than one section: a NAT gateway is idle when no workload row
        (instance, cluster, database, load balancer) sits in its network."""
        busy_networks = set()
        complete = True
        for section in sections:
            if section.category in (COMPUTE, KUBERNETES, CONTAINERS, DATABASES, LOAD_BALANCERS):
                if any(a.status != ACCESS_OK for a in section.access):
                    complete = False
                for item in section.items:
                    if item.category == COMPUTE and item.status not in (None, "running", "pending"):
                        continue
                    busy_networks.update(item.relations.get(d.REL_NETWORK, ()))
        if not complete:
            return sections
        out = []
        for section in sections:
            if section.category != NETWORKS:
                out.append(section)
                continue
            items = []
            for item in section.items:
                network = item.relations.get(d.REL_NETWORK, ())
                if item.kind == "ec2:natgateway" and item.status == "available" and network and not set(network) & busy_networks:
                    item = replace(item, flags=tuple(item.flags) + (d.FLAG_IDLE_NAT,))
                items.append(item)
            out.append(replace(section, items=tuple(items)))
        return out

    # ── networks ────────────────────────────────────────────────────────────────

    def _read_networks(self, session, region, scope) -> list:
        ec2 = self._client(session, "ec2", scope)
        items = []

        def listing(operation, key):
            return lambda _: list(_paginate(ec2, operation, key, scope))

        (vpcs, subnets, route_tables, raw_flow_logs, igws, nats, endpoints, peerings, tgw_attachments, groups, acls) = _parallel(
            lambda fn: fn(None), [
                listing("describe_vpcs", "Vpcs"), listing("describe_subnets", "Subnets"),
                listing("describe_route_tables", "RouteTables"), listing("describe_flow_logs", "FlowLogs"),
                listing("describe_internet_gateways", "InternetGateways"), listing("describe_nat_gateways", "NatGateways"),
                listing("describe_vpc_endpoints", "VpcEndpoints"), listing("describe_vpc_peering_connections", "VpcPeeringConnections"),
                listing("describe_transit_gateway_attachments", "TransitGatewayAttachments"),
                listing("describe_security_groups", "SecurityGroups"), listing("describe_network_acls", "NetworkAcls"),
            ], scope,
        )
        flow_logs = {}
        for log in raw_flow_logs:
            flow_logs.setdefault(str(log.get("ResourceId")), []).append(log)

        public_route_tables = set()
        main_route_table = {}
        subnet_route_table = {}
        for table in route_tables:
            routes = table.get("Routes") or []
            if any(str(r.get("GatewayId") or "").startswith("igw-") and r.get("DestinationCidrBlock") == "0.0.0.0/0" for r in routes):
                public_route_tables.add(table["RouteTableId"])
            for assoc in table.get("Associations") or []:
                if assoc.get("Main"):
                    main_route_table[table.get("VpcId")] = table["RouteTableId"]
                elif assoc.get("SubnetId"):
                    subnet_route_table[assoc["SubnetId"]] = table["RouteTableId"]

        def subnet_is_public(subnet) -> bool:
            table = subnet_route_table.get(subnet["SubnetId"]) or main_route_table.get(subnet.get("VpcId"))
            return table in public_route_tables

        subnets_by_vpc = {}
        for subnet in subnets:
            subnets_by_vpc.setdefault(subnet.get("VpcId"), []).append(subnet)

        for vpc in vpcs:
            vpc_id = vpc["VpcId"]
            tags = _tags(vpc.get("Tags"))
            managed, infra_id = _managed(tags)
            logs = flow_logs.get(vpc_id, [])
            own = subnets_by_vpc.get(vpc_id, [])
            flags = []
            if not logs:
                flags.append(d.FLAG_NO_FLOW_LOGS)
            if _untagged(tags):
                flags.append(d.FLAG_UNTAGGED)
            items.append(InventoryItem(
                id=vpc_id, kind="ec2:vpc", category=NETWORKS, name=_name(tags, vpc_id), region=region,
                status=vpc.get("State"), launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_vpc_console(region, f"VpcDetails:VpcId={vpc_id}"),
                counts={"subnets": len(own), "public_subnets": sum(1 for s in own if subnet_is_public(s)),
                        "flow_logs": len(logs)},
                attributes={k: v for k, v in {
                    "cidr": vpc.get("CidrBlock"), "default": "yes" if vpc.get("IsDefault") else "no",
                    "tenancy": vpc.get("InstanceTenancy"),
                    "flow_logs": ", ".join(sorted({str(log.get("LogDestinationType") or "cloud-watch-logs") for log in logs})) or "none",
                    "ipv6": ", ".join(str(b.get("Ipv6CidrBlock")) for b in vpc.get("Ipv6CidrBlockAssociationSet") or []) or None,
                }.items() if v},
                tags=clean_tags(vpc.get("Tags")), flags=tuple(flags), est_monthly_usd=0.0,
                cost_note=_kind_note("ec2:vpc"),
            ))

        for subnet in subnets:
            subnet_id = subnet["SubnetId"]
            tags = _tags(subnet.get("Tags"))
            managed, infra_id = _managed(tags)
            public = subnet_is_public(subnet)
            items.append(InventoryItem(
                id=subnet_id, kind="ec2:subnet", category=NETWORKS, name=_name(tags, subnet_id), region=region,
                status=subnet.get("State"), launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_vpc_console(region, f"SubnetDetails:subnetId={subnet_id}"),
                counts={"free_ips": int(subnet.get("AvailableIpAddressCount") or 0)},
                attributes={k: v for k, v in {
                    "cidr": subnet.get("CidrBlock"), "zone": subnet.get("AvailabilityZone"),
                    "exposure": "public" if public else "private",
                    "auto_public_ip": "yes" if subnet.get("MapPublicIpOnLaunch") else "no",
                    "route_table": subnet_route_table.get(subnet_id) or main_route_table.get(subnet.get("VpcId")),
                }.items() if v},
                relations={d.REL_NETWORK: (subnet.get("VpcId"),)} if subnet.get("VpcId") else {},
                tags=clean_tags(subnet.get("Tags")),
                flags=((d.FLAG_PUBLIC_SUBNET,) if public else ()) + ((d.FLAG_UNTAGGED,) if _untagged(tags) else ()),
                est_monthly_usd=0.0, cost_note=_kind_note("ec2:subnet"),
            ))

        for table in route_tables:
            table_id = table["RouteTableId"]
            tags = _tags(table.get("Tags"))
            managed, infra_id = _managed(tags)
            routes = [{
                "destination": str(r.get("DestinationCidrBlock") or r.get("DestinationIpv6CidrBlock") or r.get("DestinationPrefixListId") or ""),
                "target": str(r.get("GatewayId") or r.get("NatGatewayId") or r.get("TransitGatewayId") or r.get("VpcPeeringConnectionId")
                              or r.get("NetworkInterfaceId") or r.get("InstanceId") or r.get("EgressOnlyInternetGatewayId") or ""),
                "state": str(r.get("State") or ""),
            } for r in table.get("Routes") or []][:100]
            associated = [a.get("SubnetId") for a in table.get("Associations") or [] if a.get("SubnetId")]
            items.append(InventoryItem(
                id=table_id, kind="ec2:route-table", category=NETWORKS, name=_name(tags, table_id), region=region,
                status="main" if table_id in main_route_table.values() else "associated" if associated else "unassociated",
                launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_vpc_console(region, f"RouteTableDetails:RouteTableId={table_id}"),
                counts={"routes": len(routes), "subnets": len(associated)},
                attributes={"exposure": "public" if table_id in public_route_tables else "private"},
                relations={k: v for k, v in {d.REL_NETWORK: (table.get("VpcId"),) if table.get("VpcId") else (),
                                             d.REL_SUBNET: tuple(associated)}.items() if v},
                details={"routes": routes}, tags=clean_tags(table.get("Tags")), est_monthly_usd=0.0,
            ))

        for igw in igws:
            igw_id = igw["InternetGatewayId"]
            tags = _tags(igw.get("Tags"))
            managed, infra_id = _managed(tags)
            attachments = igw.get("Attachments") or []
            vpc_ids = tuple(a.get("VpcId") for a in attachments if a.get("VpcId"))
            items.append(InventoryItem(
                id=igw_id, kind="ec2:internet-gateway", category=NETWORKS, name=_name(tags, igw_id), region=region,
                status=(attachments[0].get("State") if attachments else "detached"),
                launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_vpc_console(region, f"InternetGateway:internetGatewayId={igw_id}"),
                relations={d.REL_NETWORK: vpc_ids} if vpc_ids else {}, tags=clean_tags(igw.get("Tags")),
                est_monthly_usd=0.0,
            ))

        for nat in nats:
            nat_id = nat["NatGatewayId"]
            tags = _tags(nat.get("Tags"))
            managed, infra_id = _managed(tags)
            addresses = nat.get("NatGatewayAddresses") or []
            public_ips = [a.get("PublicIp") for a in addresses if a.get("PublicIp")]
            items.append(InventoryItem(
                id=nat_id, kind="ec2:natgateway", category=NETWORKS, name=_name(tags, nat_id), region=region,
                status=nat.get("State"), created_at=_iso(nat.get("CreateTime")),
                launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_vpc_console(region, f"NatGatewayDetails:natGatewayId={nat_id}"),
                attributes={k: v for k, v in {
                    "connectivity": nat.get("ConnectivityType"), "public_ip": ", ".join(public_ips) or None,
                    "allocation": ", ".join(str(a.get("AllocationId")) for a in addresses if a.get("AllocationId")) or None,
                }.items() if v},
                relations={k: v for k, v in {d.REL_NETWORK: (nat.get("VpcId"),) if nat.get("VpcId") else (),
                                             d.REL_SUBNET: (nat.get("SubnetId"),) if nat.get("SubnetId") else ()}.items() if v},
                tags=clean_tags(nat.get("Tags")),
                flags=(d.FLAG_UNTAGGED,) if _untagged(tags) else (),
                est_monthly_usd=_kind_monthly("ec2:natgateway") if nat.get("State") in ("available", "pending") else 0.0,
                cost_note=_kind_note("ec2:natgateway"),
            ))

        for endpoint in endpoints:
            endpoint_id = endpoint["VpcEndpointId"]
            tags = _tags(endpoint.get("Tags"))
            managed, infra_id = _managed(tags)
            endpoint_type = str(endpoint.get("VpcEndpointType") or "")
            subnet_ids = tuple(endpoint.get("SubnetIds") or [])
            items.append(InventoryItem(
                id=endpoint_id, kind="ec2:vpc-endpoint", category=NETWORKS,
                name=_name(tags, str(endpoint.get("ServiceName") or endpoint_id).rsplit(".", 1)[-1]), region=region,
                status=endpoint.get("State"), created_at=_iso(endpoint.get("CreationTimestamp")),
                launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_vpc_console(region, f"EndpointDetails:vpcEndpointId={endpoint_id}"),
                attributes={k: v for k, v in {"endpoint_type": endpoint_type, "service": endpoint.get("ServiceName")}.items() if v},
                relations={k: v for k, v in {d.REL_NETWORK: (endpoint.get("VpcId"),) if endpoint.get("VpcId") else (),
                                             d.REL_SUBNET: subnet_ids,
                                             d.REL_FIREWALL: tuple(g.get("GroupId") for g in endpoint.get("Groups") or [] if g.get("GroupId"))}.items() if v},
                tags=clean_tags(endpoint.get("Tags")),
                est_monthly_usd=(round((_kind_monthly("ec2:vpc-endpoint") or 0) * max(1, len(subnet_ids)), 2)
                                 if endpoint_type == "Interface" else 0.0),
                cost_note=_kind_note("ec2:vpc-endpoint"),
            ))

        for peering in peerings:
            peering_id = peering["VpcPeeringConnectionId"]
            tags = _tags(peering.get("Tags"))
            managed, infra_id = _managed(tags)
            requester = peering.get("RequesterVpcInfo") or {}
            accepter = peering.get("AccepterVpcInfo") or {}
            items.append(InventoryItem(
                id=peering_id, kind="ec2:vpc-peering-connection", category=NETWORKS, name=_name(tags, peering_id),
                region=region, status=(peering.get("Status") or {}).get("Code"),
                launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_vpc_console(region, f"PeeringConnectionDetails:VpcPeeringConnectionId={peering_id}"),
                attributes={k: v for k, v in {
                    "requester": requester.get("VpcId"), "accepter": accepter.get("VpcId"),
                    "accepter_account": accepter.get("OwnerId"), "accepter_region": accepter.get("Region"),
                }.items() if v},
                relations={d.REL_NETWORK: tuple(v for v in (requester.get("VpcId"), accepter.get("VpcId")) if v)},
                tags=clean_tags(peering.get("Tags")), est_monthly_usd=0.0,
            ))

        for attachment in tgw_attachments:
            attachment_id = attachment["TransitGatewayAttachmentId"]
            tags = _tags(attachment.get("Tags"))
            managed, infra_id = _managed(tags)
            resource_id = str(attachment.get("ResourceId") or "")
            items.append(InventoryItem(
                id=attachment_id, kind="ec2:transit-gateway-attachment", category=NETWORKS,
                name=_name(tags, attachment_id), region=region, status=attachment.get("State"),
                created_at=_iso(attachment.get("CreationTime")), launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_vpc_console(region, f"TransitGatewayAttachmentDetails:transitGatewayAttachmentId={attachment_id}"),
                attributes={k: v for k, v in {
                    "transit_gateway": attachment.get("TransitGatewayId"), "resource_type": attachment.get("ResourceType"),
                    "resource": resource_id,
                }.items() if v},
                relations={d.REL_NETWORK: (resource_id,)} if resource_id.startswith("vpc-") else {},
                tags=clean_tags(attachment.get("Tags")), est_monthly_usd=36.5, cost_note="attachment 0.05/hour plus data processed",
            ))

        for group in groups:
            group_id = group["GroupId"]
            tags = _tags(group.get("Tags"))
            managed, infra_id = _managed(tags)
            inbound = _rule_rows(group.get("IpPermissions"))
            outbound = _rule_rows(group.get("IpPermissionsEgress"))
            flags = list(_open_flags(inbound))
            if _untagged(tags):
                flags.append(d.FLAG_UNTAGGED)
            items.append(InventoryItem(
                id=group_id, kind="ec2:security-group", category=NETWORKS,
                name=str(group.get("GroupName") or _name(tags, group_id)), region=region,
                status="open to the world" if d.FLAG_OPEN_TO_WORLD in flags else "web only" if d.FLAG_OPEN_WEB in flags else "restricted",
                launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_ec2_console(region, f"SecurityGroup:groupId={group_id}"),
                counts={"inbound_rules": len(inbound), "outbound_rules": len(outbound)},
                attributes={k: v for k, v in {"description": str(group.get("Description") or "")[:200]}.items() if v},
                relations={d.REL_NETWORK: (group.get("VpcId"),)} if group.get("VpcId") else {},
                details={"inbound": inbound, "outbound": outbound}, tags=clean_tags(group.get("Tags")),
                flags=tuple(flags), est_monthly_usd=0.0,
            ))

        for acl in acls:
            acl_id = acl["NetworkAclId"]
            tags = _tags(acl.get("Tags"))
            managed, infra_id = _managed(tags)
            entries = [{
                "rule": int(e.get("RuleNumber") or 0), "direction": "outbound" if e.get("Egress") else "inbound",
                "protocol": "all" if str(e.get("Protocol")) == "-1" else str(e.get("Protocol") or ""),
                "action": str(e.get("RuleAction") or ""), "source": str(e.get("CidrBlock") or e.get("Ipv6CidrBlock") or ""),
                "ports": (f"{e['PortRange'].get('From')}-{e['PortRange'].get('To')}" if e.get("PortRange") else "all"),
            } for e in acl.get("Entries") or []][:100]
            associated = tuple(a.get("SubnetId") for a in acl.get("Associations") or [] if a.get("SubnetId"))
            items.append(InventoryItem(
                id=acl_id, kind="ec2:network-acl", category=NETWORKS, name=_name(tags, acl_id), region=region,
                status="default" if acl.get("IsDefault") else "custom", launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_vpc_console(region, f"NetworkAclDetails:networkAclId={acl_id}"),
                counts={"entries": len(entries), "subnets": len(associated)},
                relations={k: v for k, v in {d.REL_NETWORK: (acl.get("VpcId"),) if acl.get("VpcId") else (),
                                             d.REL_SUBNET: associated}.items() if v},
                details={"entries": entries}, tags=clean_tags(acl.get("Tags")), est_monthly_usd=0.0,
            ))

        for address in _call(ec2.describe_addresses).get("Addresses", []):
            allocation = str(address.get("AllocationId") or address.get("PublicIp"))
            tags = _tags(address.get("Tags"))
            managed, infra_id = _managed(tags)
            attached = bool(address.get("AssociationId") or address.get("InstanceId") or address.get("NetworkInterfaceId"))
            items.append(InventoryItem(
                id=allocation, kind="ec2:elastic-ip", category=NETWORKS,
                name=_name(tags, str(address.get("PublicIp") or allocation)), region=region,
                status="attached" if attached else "unattached", launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_ec2_console(region, f"ElasticIpDetails:AllocationId={allocation}"),
                attributes={k: v for k, v in {
                    "public_ip": address.get("PublicIp"), "attached_to": address.get("InstanceId") or address.get("NetworkInterfaceId"),
                }.items() if v},
                relations={d.REL_PARENT: (address.get("InstanceId") or address.get("NetworkInterfaceId"),)} if attached else {},
                tags=clean_tags(address.get("Tags")),
                flags=((d.FLAG_UNATTACHED_IP,) if not attached else ()) + ((d.FLAG_UNTAGGED,) if _untagged(tags) else ()),
                est_monthly_usd=_kind_monthly("ec2:elastic-ip"), cost_note=_kind_note("ec2:elastic-ip"),
            ))
        return items

    # ── compute ─────────────────────────────────────────────────────────────────

    def _read_instances(self, session, region, scope) -> list:
        ec2 = self._client(session, "ec2", scope)
        items = []
        count = 0
        for reservation in _paginate(ec2, "describe_instances", "Reservations", scope):
            for instance in reservation.get("Instances") or []:
                count += 1
                if count > scope.max_items_per_section:
                    return items
                instance_id = instance["InstanceId"]
                tags = _tags(instance.get("Tags"))
                managed, infra_id = _managed(tags)
                state = str((instance.get("State") or {}).get("Name") or "")
                volumes = [b.get("Ebs", {}).get("VolumeId") for b in instance.get("BlockDeviceMappings") or [] if b.get("Ebs")]
                groups = tuple(g.get("GroupId") for g in instance.get("SecurityGroups") or [] if g.get("GroupId"))
                flags = []
                if state == "stopped" and volumes:
                    flags.append(d.FLAG_STOPPED_WITH_VOLUMES)
                if instance.get("PublicIpAddress") and state == "running":
                    flags.append(d.FLAG_PUBLIC_INSTANCE)
                if _untagged(tags):
                    flags.append(d.FLAG_UNTAGGED)
                instance_type = str(instance.get("InstanceType") or "")
                price = _instance_monthly(instance_type) if state == "running" else 0.0
                items.append(InventoryItem(
                    id=instance_id, kind="ec2:instance", category=COMPUTE, name=_name(tags, instance_id), region=region,
                    status=state, created_at=_iso(instance.get("LaunchTime")),
                    launchpad_managed=managed, launchpad_infra_id=infra_id,
                    console_url=_ec2_console(region, f"InstanceDetails:instanceId={instance_id}"),
                    counts={"volumes": len(volumes)},
                    attributes={k: v for k, v in {
                        "instance_type": instance_type, "zone": (instance.get("Placement") or {}).get("AvailabilityZone"),
                        "internal_ip": instance.get("PrivateIpAddress"), "public_ip": instance.get("PublicIpAddress"),
                        "platform": instance.get("PlatformDetails"), "architecture": instance.get("Architecture"),
                        "instance_profile": str((instance.get("IamInstanceProfile") or {}).get("Arn") or "").rsplit("/", 1)[-1] or None,
                        "image": instance.get("ImageId"), "key_pair": instance.get("KeyName"),
                        "lifecycle": instance.get("InstanceLifecycle") or "on-demand",
                    }.items() if v},
                    relations={k: v for k, v in {
                        d.REL_NETWORK: (instance.get("VpcId"),) if instance.get("VpcId") else (),
                        d.REL_SUBNET: (instance.get("SubnetId"),) if instance.get("SubnetId") else (),
                        d.REL_FIREWALL: groups,
                    }.items() if v},
                    details={"volumes": [{"id": str(v)} for v in volumes if v]},
                    tags=clean_tags(instance.get("Tags")), flags=tuple(flags), est_monthly_usd=price,
                    cost_note="on-demand instance hours; storage and data transfer extra" if state == "running" else "stopped: no instance hours, volumes still bill",
                ))
        return items

    def _read_autoscaling(self, session, region, scope) -> list:
        autoscaling = self._client(session, "autoscaling", scope)
        items = []
        for group in _paginate(autoscaling, "describe_auto_scaling_groups", "AutoScalingGroups", scope):
            name = group["AutoScalingGroupName"]
            tags = _tags(group.get("Tags"))
            managed, infra_id = _managed(tags)
            instances = group.get("Instances") or []
            healthy = sum(1 for i in instances if i.get("HealthStatus") == "Healthy")
            subnets = tuple(s for s in str(group.get("VPCZoneIdentifier") or "").split(",") if s)
            launch = group.get("LaunchTemplate") or (group.get("MixedInstancesPolicy") or {}).get("LaunchTemplate", {}).get("LaunchTemplateSpecification") or {}
            items.append(InventoryItem(
                id=group.get("AutoScalingGroupARN") or name, kind="autoscaling:group", category=COMPUTE, name=name,
                region=region, status=group.get("Status") or ("healthy" if healthy == len(instances) else "degraded"),
                created_at=_iso(group.get("CreatedTime")), launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_ec2_console(region, f"AutoScalingGroupDetails:id={quote(name)};view=details"),
                counts={"instances": len(instances), "healthy": healthy, "min": int(group.get("MinSize") or 0),
                        "max": int(group.get("MaxSize") or 0), "desired": int(group.get("DesiredCapacity") or 0)},
                attributes={k: v for k, v in {
                    "launch_template": launch.get("LaunchTemplateName"), "launch_configuration": group.get("LaunchConfigurationName"),
                    "zones": ", ".join(group.get("AvailabilityZones") or []),
                    "health_check": group.get("HealthCheckType"),
                }.items() if v},
                relations={d.REL_SUBNET: subnets} if subnets else {},
                details={"instances": [{"id": str(i.get("InstanceId")), "state": str(i.get("LifecycleState")),
                                        "health": str(i.get("HealthStatus")), "type": str(i.get("InstanceType") or "")}
                                       for i in instances[:50]]},
                tags=clean_tags(group.get("Tags")), flags=(d.FLAG_UNTAGGED,) if _untagged(tags) else (),
                est_monthly_usd=0.0, cost_note="free; its instances are listed and priced separately",
            ))
        return items

    # ── kubernetes ──────────────────────────────────────────────────────────────

    def _read_eks(self, session, region, scope) -> list:
        eks = self._client(session, "eks", scope)
        items = []
        for name in _paginate(eks, "list_clusters", "clusters", scope):
            arn = f"arn:aws:eks:{region}::cluster/{name}"
            console = _console(region, f"eks/home?region={region}#/clusters/{name}")
            try:
                cluster = _call(eks.describe_cluster, name=name)["cluster"]
            except _Denied:
                items.append(InventoryItem(
                    id=arn, kind="eks:cluster", category=KUBERNETES, name=name, region=region,
                    console_url=console, access=ITEM_ACCESS_LIMITED, est_monthly_usd=EKS_CONTROL_PLANE_MONTHLY,
                    cost_note="control plane; nodes extra",
                ))
                continue
            tags = _tags(cluster.get("tags"))
            managed, infra_id = _managed(tags)
            counts = {}
            node_groups = []
            try:
                groups = list(_paginate(eks, "list_nodegroups", "nodegroups", scope, clusterName=name))
                counts["node_groups"] = len(groups)
                nodes = 0
                for group in groups[:MAX_NODEGROUPS_DETAILED]:
                    detail = _call(eks.describe_nodegroup, clusterName=name, nodegroupName=group)["nodegroup"]
                    scaling = detail.get("scalingConfig") or {}
                    nodes += int(scaling.get("desiredSize") or 0)
                    node_groups.append({
                        "name": group, "status": str(detail.get("status") or ""), "desired": int(scaling.get("desiredSize") or 0),
                        "min": int(scaling.get("minSize") or 0), "max": int(scaling.get("maxSize") or 0),
                        "instance_types": ", ".join(detail.get("instanceTypes") or []), "version": str(detail.get("version") or ""),
                        "capacity": str(detail.get("capacityType") or ""),
                    })
                counts["nodes"] = nodes
                counts["fargate_profiles"] = len(list(_paginate(
                    eks, "list_fargate_profiles", "fargateProfileNames", scope, clusterName=name,
                )))
            except _Denied:
                pass
            vpc = cluster.get("resourcesVpcConfig") or {}
            version = cluster.get("version")
            eol_flags, eol_attrs = _support_flags(EKS_STANDARD_SUPPORT_END, version)
            flags = list(eol_flags)
            if vpc.get("endpointPublicAccess") and "0.0.0.0/0" in (vpc.get("publicAccessCidrs") or ["0.0.0.0/0"]):
                flags.append(d.FLAG_INTERNET_FACING)
            if _untagged(tags):
                flags.append(d.FLAG_UNTAGGED)
            logging_types = [t.get("types") for t in (cluster.get("logging") or {}).get("clusterLogging") or [] if t.get("enabled")]
            items.append(InventoryItem(
                id=cluster.get("arn") or arn, kind="eks:cluster", category=KUBERNETES, name=name, region=region,
                status=cluster.get("status"), version=version, created_at=_iso(cluster.get("createdAt")),
                launchpad_managed=managed, launchpad_infra_id=infra_id, console_url=console, counts=counts,
                attributes={k: v for k, v in {
                    "mode": "auto" if (cluster.get("computeConfig") or {}).get("enabled") else "standard",
                    "endpoint_access": ("public and private" if vpc.get("endpointPublicAccess") and vpc.get("endpointPrivateAccess")
                                        else "public" if vpc.get("endpointPublicAccess") else "private"),
                    "platform_version": cluster.get("platformVersion"),
                    "control_plane_logs": ", ".join(sorted({t for types in logging_types for t in types})) or "off",
                    **eol_attrs,
                }.items() if v},
                relations={k: v for k, v in {
                    d.REL_NETWORK: (vpc.get("vpcId"),) if vpc.get("vpcId") else (),
                    d.REL_SUBNET: tuple(vpc.get("subnetIds") or []),
                    d.REL_FIREWALL: tuple(g for g in [vpc.get("clusterSecurityGroupId"), *(vpc.get("securityGroupIds") or [])] if g),
                }.items() if v},
                details={"node_groups": node_groups} if node_groups else {},
                tags=clean_tags(cluster.get("tags")), flags=tuple(flags),
                est_monthly_usd=EKS_CONTROL_PLANE_MONTHLY, cost_note="control plane; nodes extra",
            ))
        return items

    # ── containers ──────────────────────────────────────────────────────────────

    def _read_ecs(self, session, region, scope) -> list:
        ecs = self._client(session, "ecs", scope)
        arns = list(_paginate(ecs, "list_clusters", "clusterArns", scope))
        items = []
        for start in range(0, len(arns), DESCRIBE_BATCH):
            batch = arns[start:start + DESCRIBE_BATCH]
            response = _call(ecs.describe_clusters, clusters=batch, include=["TAGS", "STATISTICS"])
            for cluster in response.get("clusters", []):
                name = cluster.get("clusterName") or cluster["clusterArn"].rsplit("/", 1)[-1]
                tags = _tags(cluster.get("tags"))
                managed, infra_id = _managed(tags)
                running = int(cluster.get("runningTasksCount") or 0)
                counts = {
                    "services": int(cluster.get("activeServicesCount") or 0), "tasks": running,
                    "pending_tasks": int(cluster.get("pendingTasksCount") or 0),
                    "container_instances": int(cluster.get("registeredContainerInstancesCount") or 0),
                }
                providers = ", ".join(cluster.get("capacityProviders") or [])
                items.append(InventoryItem(
                    id=cluster["clusterArn"], kind="ecs:cluster", category=CONTAINERS, name=name, region=region,
                    status=cluster.get("status"), launchpad_managed=managed, launchpad_infra_id=infra_id,
                    console_url=_console(region, f"ecs/v2/clusters/{name}/services?region={region}"), counts=counts,
                    attributes={k: v for k, v in {"capacity_providers": providers or None}.items() if v},
                    tags=clean_tags(cluster.get("tags")), flags=(d.FLAG_UNTAGGED,) if _untagged(tags) else (),
                    est_monthly_usd=round(running * FARGATE_TASK_MONTHLY, 2) if running else 0.0,
                    cost_note="running tasks at 0.25 vCPU / 0.5 GB; the cluster itself is free",
                ))
        return items

    # ── databases ───────────────────────────────────────────────────────────────

    def _read_rds(self, session, region, scope) -> list:
        rds = self._client(session, "rds", scope)
        items = []
        for db in _paginate(rds, "describe_db_instances", "DBInstances", scope):
            tags = _tags(db.get("TagList"))
            managed, infra_id = _managed(tags)
            ident = db["DBInstanceIdentifier"]
            engine = str(db.get("Engine") or "")
            version = db.get("EngineVersion")
            eol_flags, eol_attrs = _support_flags(RDS_STANDARD_SUPPORT_END.get(engine, {}), version)
            flags = list(eol_flags)
            if db.get("PubliclyAccessible"):
                flags.append(d.FLAG_PUBLIC_DATABASE)
            if db.get("StorageEncrypted") is False:
                flags.append(d.FLAG_UNENCRYPTED)
            if int(db.get("BackupRetentionPeriod") or 0) == 0 and not db.get("DBClusterIdentifier"):
                flags.append(d.FLAG_NO_BACKUPS)
            if db.get("MultiAZ") is False and not db.get("DBClusterIdentifier"):
                flags.append(d.FLAG_SINGLE_AZ)
            if _untagged(tags):
                flags.append(d.FLAG_UNTAGGED)
            subnet_group = db.get("DBSubnetGroup") or {}
            items.append(InventoryItem(
                id=db.get("DBInstanceArn") or ident, kind="rds:db", category=DATABASES, name=ident, region=region,
                status=db.get("DBInstanceStatus"), version=version,
                created_at=_iso(db.get("InstanceCreateTime")), launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_console(region, f"rds/home?region={region}#database:id={ident};is-cluster=false"),
                counts={"backup_days": int(db.get("BackupRetentionPeriod") or 0), "storage_gib": int(db.get("AllocatedStorage") or 0)},
                attributes={k: v for k, v in {
                    "engine": engine, "instance_class": db.get("DBInstanceClass"), "cluster": db.get("DBClusterIdentifier"),
                    "multi_az": "yes" if db.get("MultiAZ") else "no", "encrypted": "yes" if db.get("StorageEncrypted") else "no",
                    "publicly_accessible": "yes" if db.get("PubliclyAccessible") else "no",
                    "storage_type": db.get("StorageType"), "zone": db.get("AvailabilityZone"),
                    "auto_minor_upgrade": "yes" if db.get("AutoMinorVersionUpgrade") else "no",
                    "deletion_protection": "yes" if db.get("DeletionProtection") else "no",
                    **eol_attrs,
                }.items() if v},
                relations={k: v for k, v in {
                    d.REL_NETWORK: (subnet_group.get("VpcId"),) if subnet_group.get("VpcId") else (),
                    d.REL_SUBNET: tuple(s.get("SubnetIdentifier") for s in subnet_group.get("Subnets") or [] if s.get("SubnetIdentifier")),
                    d.REL_FIREWALL: tuple(g.get("VpcSecurityGroupId") for g in db.get("VpcSecurityGroups") or [] if g.get("VpcSecurityGroupId")),
                }.items() if v},
                tags=clean_tags(db.get("TagList")), flags=tuple(flags),
                est_monthly_usd=_class_price(DB_CLASS_MONTHLY, db.get("DBInstanceClass")),
                cost_note="instance only; storage and backups extra",
            ))
        for cluster in _paginate(rds, "describe_db_clusters", "DBClusters", scope):
            tags = _tags(cluster.get("TagList"))
            managed, infra_id = _managed(tags)
            ident = cluster["DBClusterIdentifier"]
            engine = str(cluster.get("Engine") or "")
            version = cluster.get("EngineVersion")
            eol_flags, eol_attrs = _support_flags(RDS_STANDARD_SUPPORT_END.get(engine, {}), version)
            flags = list(eol_flags)
            if cluster.get("StorageEncrypted") is False:
                flags.append(d.FLAG_UNENCRYPTED)
            if int(cluster.get("BackupRetentionPeriod") or 0) == 0:
                flags.append(d.FLAG_NO_BACKUPS)
            if cluster.get("MultiAZ") is False:
                flags.append(d.FLAG_SINGLE_AZ)
            if _untagged(tags):
                flags.append(d.FLAG_UNTAGGED)
            items.append(InventoryItem(
                id=cluster.get("DBClusterArn") or ident, kind="rds:cluster", category=DATABASES, name=ident,
                region=region, status=cluster.get("Status"), version=version,
                created_at=_iso(cluster.get("ClusterCreateTime")), launchpad_managed=managed,
                launchpad_infra_id=infra_id,
                console_url=_console(region, f"rds/home?region={region}#database:id={ident};is-cluster=true"),
                counts={"members": len(cluster.get("DBClusterMembers") or []), "backup_days": int(cluster.get("BackupRetentionPeriod") or 0)},
                attributes={k: v for k, v in {
                    "engine": engine, "multi_az": "yes" if cluster.get("MultiAZ") else "no",
                    "encrypted": "yes" if cluster.get("StorageEncrypted") else "no",
                    "deletion_protection": "yes" if cluster.get("DeletionProtection") else "no", **eol_attrs,
                }.items() if v},
                relations={d.REL_FIREWALL: tuple(g.get("VpcSecurityGroupId") for g in cluster.get("VpcSecurityGroups") or [] if g.get("VpcSecurityGroupId"))}
                if cluster.get("VpcSecurityGroups") else {},
                tags=clean_tags(cluster.get("TagList")), flags=tuple(flags),
                cost_note="cluster storage and backups; instances listed separately",
            ))
        return items

    def _read_elasticache(self, session, region, scope) -> list:
        cache = self._client(session, "elasticache", scope)
        items = []
        for group in _paginate(cache, "describe_replication_groups", "ReplicationGroups", scope):
            ident = group["ReplicationGroupId"]
            nodes = len(group.get("MemberClusters") or [])
            node_type = group.get("CacheNodeType")
            price = _class_price(CACHE_NODE_MONTHLY, node_type)
            flags = []
            if group.get("AtRestEncryptionEnabled") is False or group.get("TransitEncryptionEnabled") is False:
                flags.append(d.FLAG_UNENCRYPTED)
            if str(group.get("MultiAZ") or "").lower() == "disabled":
                flags.append(d.FLAG_SINGLE_AZ)
            items.append(InventoryItem(
                id=group.get("ARN") or ident, kind="elasticache:replicationgroup", category=DATABASES, name=ident,
                region=region, status=group.get("Status"),
                created_at=_iso(group.get("ReplicationGroupCreateTime")),
                console_url=_console(region, f"elasticache/home?region={region}#/redis/{ident}"),
                counts={"nodes": nodes},
                attributes={k: v for k, v in {
                    "engine": str(group.get("Engine") or "redis"), "instance_class": node_type,
                    "multi_az": str(group.get("MultiAZ") or "").lower() or None,
                    "encrypted": ("yes" if group.get("AtRestEncryptionEnabled") and group.get("TransitEncryptionEnabled")
                                  else "partial" if group.get("AtRestEncryptionEnabled") or group.get("TransitEncryptionEnabled") else "no"),
                    "cluster_mode": str(group.get("ClusterMode") or "").lower() or None,
                }.items() if v},
                flags=tuple(flags),
                est_monthly_usd=round(price * nodes, 2) if price is not None and nodes else None,
                cost_note="per node",
            ))
        return items

    # ── load balancers ──────────────────────────────────────────────────────────

    def _read_load_balancers(self, session, region, scope) -> list:
        elb = self._client(session, "elbv2", scope)
        balancers = list(_paginate(elb, "describe_load_balancers", "LoadBalancers", scope))
        tags_by_arn = {}
        for start in range(0, len(balancers), ELB_TAG_BATCH):
            arns = [b["LoadBalancerArn"] for b in balancers[start:start + ELB_TAG_BATCH]]
            try:
                for desc in _call(elb.describe_tags, ResourceArns=arns).get("TagDescriptions", []):
                    tags_by_arn[desc["ResourceArn"]] = desc.get("Tags") or []
            except _Denied:
                break

        def detail(lb):
            arn = lb["LoadBalancerArn"]
            listeners, targets = [], []
            try:
                for listener in _call(elb.describe_listeners, LoadBalancerArn=arn).get("Listeners", []):
                    actions = listener.get("DefaultActions") or []
                    listeners.append({
                        "protocol": str(listener.get("Protocol") or ""), "port": int(listener.get("Port") or 0),
                        "action": ", ".join(str(a.get("Type") or "") for a in actions),
                        "certificate": "yes" if listener.get("Certificates") else "no",
                    })
                for group in _call(elb.describe_target_groups, LoadBalancerArn=arn).get("TargetGroups", []):
                    health = _call(elb.describe_target_health, TargetGroupArn=group["TargetGroupArn"]).get("TargetHealthDescriptions", [])
                    targets.append({
                        "name": str(group.get("TargetGroupName") or ""), "protocol": str(group.get("Protocol") or ""),
                        "port": int(group.get("Port") or 0), "target_type": str(group.get("TargetType") or ""),
                        "targets": len(health), "healthy": sum(1 for h in health if (h.get("TargetHealth") or {}).get("State") == "healthy"),
                    })
            except _Denied:
                return listeners, targets, True
            return listeners, targets, False

        details = _parallel(detail, balancers[:MAX_LBS_DETAILED], scope)
        items = []
        for index, lb in enumerate(balancers):
            arn = lb["LoadBalancerArn"]
            raw_tags = tags_by_arn.get(arn, [])
            tags = _tags(raw_tags)
            managed, infra_id = _managed(tags)
            lb_type = str(lb.get("Type") or "")
            listeners, targets, limited = details[index] if index < len(details) else ([], [], False)
            total = sum(t["targets"] for t in targets)
            healthy = sum(t["healthy"] for t in targets)
            flags = []
            if lb.get("Scheme") == "internet-facing":
                flags.append(d.FLAG_INTERNET_FACING)
            if index < len(details) and not limited and healthy == 0 and (lb.get("State") or {}).get("Code") == "active":
                flags.append(d.FLAG_NO_HEALTHY_TARGETS)
            if _untagged(tags):
                flags.append(d.FLAG_UNTAGGED)
            zones = lb.get("AvailabilityZones") or []
            items.append(InventoryItem(
                id=arn, kind="elasticloadbalancing:loadbalancer", category=LOAD_BALANCERS,
                name=lb.get("LoadBalancerName") or arn.rsplit("/", 2)[-2], region=region,
                status=(lb.get("State") or {}).get("Code"), created_at=_iso(lb.get("CreatedTime")),
                launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_console(region, f"ec2/home?region={region}#LoadBalancer:loadBalancerArn={arn}"),
                counts={k: v for k, v in {"listeners": len(listeners), "target_groups": len(targets),
                                          "targets": total, "healthy_targets": healthy}.items()
                        if index < len(details)},
                attributes={k: v for k, v in {
                    "lb_type": lb_type, "scheme": lb.get("Scheme"), "dns_name": lb.get("DNSName"),
                    "ip_address_type": lb.get("IpAddressType"),
                    "zones": ", ".join(str(z.get("ZoneName")) for z in zones) or None,
                }.items() if v},
                relations={k: v for k, v in {
                    d.REL_NETWORK: (lb.get("VpcId"),) if lb.get("VpcId") else (),
                    d.REL_SUBNET: tuple(z.get("SubnetId") for z in zones if z.get("SubnetId")),
                    d.REL_FIREWALL: tuple(lb.get("SecurityGroups") or []),
                }.items() if v},
                details={k: v for k, v in {"listeners": listeners, "target_groups": targets}.items() if v},
                tags=clean_tags(raw_tags), flags=tuple(flags),
                access=ITEM_ACCESS_LIMITED if limited else d.ITEM_ACCESS_FULL,
                est_monthly_usd=ALB_MONTHLY if lb_type in ("application", "network") else None,
                cost_note="hourly charge; capacity units extra",
            ))
        return items

    # ── storage ─────────────────────────────────────────────────────────────────

    def _read_buckets(self, session, region, scope) -> list:
        from botocore.exceptions import ClientError

        s3 = self._client(session, "s3", scope)
        buckets = _call(s3.list_buckets).get("Buckets", [])[:scope.max_items_per_section]

        def absent(error, *codes) -> bool:
            return _error_code(error) in codes

        def detail(bucket):
            name = bucket["Name"]
            out = {"region": None, "public_block": None, "policy_public": None, "versioning": None,
                   "encryption": None, "tags": [], "limited": False}
            try:
                location = _call(s3.get_bucket_location, Bucket=name).get("LocationConstraint")
                out["region"] = location or "us-east-1"
            except _Denied:
                out["limited"] = True
                return out
            except ClientError:
                out["region"] = None
            try:
                block = _call(s3.get_public_access_block, Bucket=name).get("PublicAccessBlockConfiguration", {})
                out["public_block"] = all(block.get(k) for k in (
                    "BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets"))
            except _Denied:
                out["limited"] = True
            except ClientError as e:
                if absent(e, "NoSuchPublicAccessBlockConfiguration"):
                    out["public_block"] = False
            try:
                out["policy_public"] = bool((_call(s3.get_bucket_policy_status, Bucket=name).get("PolicyStatus") or {}).get("IsPublic"))
            except _Denied:
                out["limited"] = True
            except ClientError as e:
                if absent(e, "NoSuchBucketPolicy"):
                    out["policy_public"] = False
            try:
                out["versioning"] = str(_call(s3.get_bucket_versioning, Bucket=name).get("Status") or "Disabled")
            except _Denied:
                out["limited"] = True
            except ClientError:
                pass
            try:
                rules = _call(s3.get_bucket_encryption, Bucket=name).get("ServerSideEncryptionConfiguration", {}).get("Rules", [])
                out["encryption"] = ", ".join(sorted({
                    str((r.get("ApplyServerSideEncryptionByDefault") or {}).get("SSEAlgorithm") or "") for r in rules
                })) or "none"
            except _Denied:
                out["limited"] = True
            except ClientError as e:
                if absent(e, "ServerSideEncryptionConfigurationNotFoundError"):
                    out["encryption"] = "none"
            try:
                out["tags"] = _call(s3.get_bucket_tagging, Bucket=name).get("TagSet", [])
            except _Denied:
                out["limited"] = True
            except ClientError:
                pass
            return out

        details = _parallel(detail, buckets[:MAX_BUCKETS_DETAILED], scope)
        items = []
        for index, bucket in enumerate(buckets):
            name = bucket["Name"]
            info = details[index] if index < len(details) else None
            tags = _tags(info["tags"]) if info else {}
            managed, infra_id = _managed(tags)
            flags = []
            if info and not info["limited"]:
                if info["public_block"] is False or info["policy_public"]:
                    flags.append(d.FLAG_PUBLIC_BUCKET)
                if info["encryption"] == "none":
                    flags.append(d.FLAG_UNENCRYPTED)
                if info["versioning"] and info["versioning"] != "Enabled":
                    flags.append(d.FLAG_NO_VERSIONING)
                if _untagged(tags):
                    flags.append(d.FLAG_UNTAGGED)
            items.append(InventoryItem(
                id=f"arn:aws:s3:::{name}", kind="s3:bucket", category=STORAGE, name=name,
                region=(info or {}).get("region") or GLOBAL, created_at=_iso(bucket.get("CreationDate")),
                status=("public" if d.FLAG_PUBLIC_BUCKET in flags else "private") if info and not info["limited"] else None,
                launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=f"https://s3.console.aws.amazon.com/s3/buckets/{name}",
                attributes={k: v for k, v in ({
                    "public_access_block": "all four on" if info["public_block"] else "incomplete" if info["public_block"] is False else None,
                    "bucket_policy": "public" if info["policy_public"] else "not public" if info["policy_public"] is False else None,
                    "versioning": info["versioning"], "encryption": info["encryption"],
                } if info else {}).items() if v},
                tags=clean_tags((info or {}).get("tags")), flags=tuple(flags),
                access=ITEM_ACCESS_LIMITED if info is None or info["limited"] else d.ITEM_ACCESS_FULL,
                cost_note=f"{S3_GB_MONTHLY}/GB-month of objects; metadata only, no object was listed or read",
            ))
        return items

    def _read_volumes(self, session, region, scope) -> list:
        ec2 = self._client(session, "ec2", scope)
        items = []
        for volume in _paginate(ec2, "describe_volumes", "Volumes", scope):
            volume_id = volume["VolumeId"]
            tags = _tags(volume.get("Tags"))
            managed, infra_id = _managed(tags)
            attachments = volume.get("Attachments") or []
            size = int(volume.get("Size") or 0)
            volume_type = str(volume.get("VolumeType") or "gp2")
            flags = []
            if volume.get("State") == "available":
                flags.append(d.FLAG_UNATTACHED_VOLUME)
            if volume.get("Encrypted") is False:
                flags.append(d.FLAG_UNENCRYPTED)
            if _untagged(tags):
                flags.append(d.FLAG_UNTAGGED)
            items.append(InventoryItem(
                id=volume_id, kind="ec2:volume", category=STORAGE, name=_name(tags, volume_id), region=region,
                status=volume.get("State"), created_at=_iso(volume.get("CreateTime")),
                launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_ec2_console(region, f"VolumeDetails:volumeId={volume_id}"),
                counts={"gib": size, "iops": int(volume.get("Iops") or 0)},
                attributes={k: v for k, v in {
                    "volume_type": volume_type, "zone": volume.get("AvailabilityZone"),
                    "encrypted": "yes" if volume.get("Encrypted") else "no",
                    "attached_to": ", ".join(str(a.get("InstanceId")) for a in attachments if a.get("InstanceId")) or None,
                    "device": ", ".join(str(a.get("Device")) for a in attachments if a.get("Device")) or None,
                }.items() if v},
                relations={d.REL_PARENT: tuple(a.get("InstanceId") for a in attachments if a.get("InstanceId"))} if attachments else {},
                tags=clean_tags(volume.get("Tags")), flags=tuple(flags),
                est_monthly_usd=round(size * EBS_GB_MONTHLY.get(volume_type, 0.08), 2),
                cost_note=f"{EBS_GB_MONTHLY.get(volume_type, 0.08)}/GB-month, attached or not",
            ))
        snapshots = list(_paginate(ec2, "describe_snapshots", "Snapshots", scope, OwnerIds=["self"]))
        if snapshots:
            total = sum(int(s.get("VolumeSize") or 0) for s in snapshots)
            items.append(InventoryItem(
                id=f"snapshots:{region}", kind="ec2:snapshot", category=STORAGE, name=f"EBS snapshots ({len(snapshots)})",
                region=region, status="completed" if all(s.get("State") == "completed" for s in snapshots) else "mixed",
                console_url=_ec2_console(region, "Snapshots:visibility=owned-by-me"),
                counts={"snapshots": len(snapshots), "gib": total,
                        "unencrypted": sum(1 for s in snapshots if s.get("Encrypted") is False)},
                attributes={"summary": "one row for every snapshot this account owns in the region"},
                est_monthly_usd=round(total * SNAPSHOT_GB_MONTHLY, 2),
                cost_note=f"{SNAPSHOT_GB_MONTHLY}/GB-month on the source volumes' full size (an upper bound; snapshots are incremental)",
            ))
        return items

    # ── registries ──────────────────────────────────────────────────────────────

    def _read_ecr(self, session, region, scope) -> list:
        ecr = self._client(session, "ecr", scope)
        repos = list(_paginate(ecr, "describe_repositories", "repositories", scope))

        def count_images(repo):
            try:
                page = _call(ecr.list_images, repositoryName=repo["repositoryName"], maxResults=1000)
                ids = page.get("imageIds", [])
                return len(ids), bool(page.get("nextToken")), None
            except _Denied:
                return None, False, None

        def tags_of(repo):
            try:
                return _call(ecr.list_tags_for_resource, resourceArn=repo["repositoryArn"]).get("tags", [])
            except _Denied:
                return None

        counts = _parallel(count_images, repos[:MAX_REPOS_COUNTED], scope)
        tag_lists = _parallel(tags_of, repos[:MAX_REPOS_COUNTED], scope)
        items = []
        for index, repo in enumerate(repos):
            name = repo["repositoryName"]
            images, more, _ = counts[index] if index < len(counts) else (None, False, None)
            raw_tags = tag_lists[index] if index < len(tag_lists) else None
            tags = _tags(raw_tags or [])
            managed, infra_id = _managed(tags)
            encryption = (repo.get("encryptionConfiguration") or {}).get("encryptionType")
            items.append(InventoryItem(
                id=repo.get("repositoryArn") or name, kind="ecr:repository", category=REGISTRIES, name=name, region=region,
                status="scan on push" if (repo.get("imageScanningConfiguration") or {}).get("scanOnPush") else "no scan on push",
                created_at=_iso(repo.get("createdAt")), launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_console(region, f"ecr/repositories/private/{repo.get('registryId', '')}/{name}?region={region}"),
                counts={"images": images} if images is not None else {},
                attributes={k: v for k, v in {
                    "uri": repo.get("repositoryUri"), "tag_mutability": str(repo.get("imageTagMutability") or "").lower() or None,
                    "encryption": str(encryption or "").lower() or None,
                    "image_count": "1000 or more" if more else None,
                }.items() if v},
                tags=clean_tags(raw_tags), access=ITEM_ACCESS_LIMITED if raw_tags is None and index < len(tag_lists) else d.ITEM_ACCESS_FULL,
                flags=(d.FLAG_UNTAGGED,) if raw_tags is not None and _untagged(tags) else (),
                est_monthly_usd=_kind_monthly("ecr:repository"), cost_note=_kind_note("ecr:repository"),
            ))
        return items

    # ── dns, cdn, identity, observability ───────────────────────────────────────

    def _read_route53(self, session, region, scope) -> list:
        route53 = self._client(session, "route53", scope)
        items = []
        for zone in _paginate(route53, "list_hosted_zones", "HostedZones", scope):
            zone_id = str(zone.get("Id") or "").rsplit("/", 1)[-1]
            private = bool((zone.get("Config") or {}).get("PrivateZone"))
            items.append(InventoryItem(
                id=zone_id, kind="route53:hostedzone", category=DNS, name=str(zone.get("Name") or zone_id).rstrip("."),
                region=GLOBAL, status="private" if private else "public",
                console_url=f"https://us-east-1.console.aws.amazon.com/route53/v2/hostedzones#ListRecordSets/{zone_id}",
                counts={"records": int(zone.get("ResourceRecordSetCount") or 0)},
                attributes={k: v for k, v in {"comment": str((zone.get("Config") or {}).get("Comment") or "")[:200] or None}.items() if v},
                est_monthly_usd=_kind_monthly("route53:hostedzone"), cost_note=_kind_note("route53:hostedzone"),
            ))
        return items

    def _read_cloudfront(self, session, region, scope) -> list:
        from botocore.exceptions import ClientError

        cloudfront = self._client(session, "cloudfront", scope)
        items = []
        try:
            pages = list(cloudfront.get_paginator("list_distributions").paginate())
        except ClientError as e:
            if _error_code(e) in DENIED_CODES:
                raise _Denied(_error_code(e)) from e
            raise
        for page in pages:
            for dist in (page.get("DistributionList") or {}).get("Items") or []:
                if len(items) >= scope.max_items_per_section:
                    return items
                dist_id = dist["Id"]
                aliases = (dist.get("Aliases") or {}).get("Items") or []
                origins = [str(o.get("DomainName") or "") for o in (dist.get("Origins") or {}).get("Items") or []]
                items.append(InventoryItem(
                    id=dist.get("ARN") or dist_id, kind="cloudfront:distribution", category=CDN,
                    name=aliases[0] if aliases else str(dist.get("DomainName") or dist_id), region=GLOBAL,
                    status=("disabled" if dist.get("Enabled") is False else str(dist.get("Status") or "")).lower(),
                    created_at=_iso(dist.get("LastModifiedTime")),
                    console_url=f"https://us-east-1.console.aws.amazon.com/cloudfront/v4/home#/distributions/{dist_id}",
                    counts={"origins": len(origins), "aliases": len(aliases)},
                    attributes={k: v for k, v in {
                        "domain": dist.get("DomainName"), "aliases": ", ".join(aliases) or None, "origins": ", ".join(origins) or None,
                        "price_class": dist.get("PriceClass"), "http_version": dist.get("HttpVersion"),
                        "comment": str(dist.get("Comment") or "")[:200] or None,
                    }.items() if v},
                    details={"origins": [{"domain": str(o.get("DomainName") or ""), "id": str(o.get("Id") or "")}
                                         for o in (dist.get("Origins") or {}).get("Items") or []]},
                    flags=(d.FLAG_INTERNET_FACING,) if dist.get("Enabled") else (),
                    est_monthly_usd=_kind_monthly("cloudfront:distribution"), cost_note=_kind_note("cloudfront:distribution"),
                ))
        return items

    def _read_iam(self, session, region, scope) -> list:
        from botocore.exceptions import ClientError

        iam = self._client(session, "iam", scope)
        items = []
        try:
            summary = _call(iam.get_account_summary).get("SummaryMap", {})
            items.append(InventoryItem(
                id="iam:account-summary", kind="iam:account", category=IDENTITY, name="IAM in this account", region=GLOBAL,
                status="mfa on root" if summary.get("AccountMFAEnabled") else "no mfa on root",
                console_url="https://us-east-1.console.aws.amazon.com/iam/home#/home",
                counts={"roles": int(summary.get("Roles") or 0), "users": int(summary.get("Users") or 0),
                        "groups": int(summary.get("Groups") or 0), "policies": int(summary.get("Policies") or 0),
                        "access_keys_per_user_quota": int(summary.get("AccessKeysPerUserQuota") or 0)},
                attributes={"summary": "counts only; no user, key or policy document was read"},
                est_monthly_usd=0.0, cost_note="free",
            ))
        except _Denied:
            pass
        try:
            role = _call(iam.get_role, RoleName=ROLE_NAME).get("Role", {})
        except ClientError as e:
            if _error_code(e) == "NoSuchEntity":
                return items
            raise
        attached = _call(iam.list_attached_role_policies, RoleName=ROLE_NAME).get("AttachedPolicies", [])
        inline = _call(iam.list_role_policies, RoleName=ROLE_NAME).get("PolicyNames", [])
        last_used = (role.get("RoleLastUsed") or {})
        items.append(InventoryItem(
            id=role.get("Arn") or ROLE_NAME, kind="iam:role", category=IDENTITY, name=ROLE_NAME, region=GLOBAL,
            status="used" if last_used.get("LastUsedDate") else "never used", created_at=_iso(role.get("CreateDate")),
            launchpad_managed=True,
            console_url=f"https://us-east-1.console.aws.amazon.com/iam/home#/roles/details/{ROLE_NAME}",
            counts={"attached_policies": len(attached), "inline_policies": len(inline)},
            attributes={k: v for k, v in {
                "last_used": _iso(last_used.get("LastUsedDate")), "last_used_region": last_used.get("Region"),
                "max_session": f"{int(role.get('MaxSessionDuration') or 3600) // 60} min",
                "policies": ", ".join(str(p.get("PolicyName")) for p in attached) or None,
                "trust": "web identity" if "Federated" in str(role.get("AssumeRolePolicyDocument") or "") else "account principal",
            }.items() if v},
            tags=clean_tags(role.get("Tags")), est_monthly_usd=0.0, cost_note="free",
        ))
        return items

    def _read_alarms(self, session, region, scope) -> list:
        cloudwatch = self._client(session, "cloudwatch", scope)
        items = []
        for alarm in _paginate(cloudwatch, "describe_alarms", "MetricAlarms", scope):
            name = alarm["AlarmName"]
            items.append(InventoryItem(
                id=alarm.get("AlarmArn") or name, kind="cloudwatch:alarm", category=OBSERVABILITY, name=name, region=region,
                status=str(alarm.get("StateValue") or "").lower(), created_at=_iso(alarm.get("AlarmConfigurationUpdatedTimestamp")),
                console_url=_console(region, f"cloudwatch/home?region={region}#alarmsV2:alarm/{quote(name)}"),
                counts={"actions": len(alarm.get("AlarmActions") or [])},
                attributes={k: v for k, v in {
                    "metric": f"{alarm.get('Namespace') or ''} {alarm.get('MetricName') or ''}".strip() or None,
                    "threshold": (f"{alarm.get('Statistic') or ''} {alarm.get('ComparisonOperator') or ''} {alarm.get('Threshold')}".strip()
                                  if alarm.get("Threshold") is not None else None),
                    "actions_enabled": "yes" if alarm.get("ActionsEnabled") else "no",
                    "state_reason": str(alarm.get("StateReason") or "")[:200] or None,
                }.items() if v},
                est_monthly_usd=0.1, cost_note="0.10/month per standard-resolution alarm",
            ))
        return items

    def _read_log_groups(self, session, region, scope) -> list:
        logs = self._client(session, "logs", scope)
        items = []
        for group in _paginate(logs, "describe_log_groups", "logGroups", scope):
            name = group["logGroupName"]
            stored = int(group.get("storedBytes") or 0)
            retention = group.get("retentionInDays")
            gib = round(stored / 1024 ** 3, 2)
            items.append(InventoryItem(
                id=group.get("arn") or name, kind="logs:log-group", category=OBSERVABILITY, name=name, region=region,
                status=f"{retention} day retention" if retention else "never expires",
                created_at=_iso(datetime.fromtimestamp(group["creationTime"] / 1000, UTC)) if group.get("creationTime") else None,
                console_url=_console(region, f"cloudwatch/home?region={region}#logsV2:log-groups/log-group/{quote(name, safe='')}"),
                counts={"stored_mib": int(stored / 1024 ** 2), "retention_days": int(retention or 0)},
                attributes={k: v for k, v in {
                    "log_class": group.get("logGroupClass"), "encrypted": "kms" if group.get("kmsKeyId") else "default",
                }.items() if v},
                flags=(d.FLAG_NO_RETENTION,) if not retention else (),
                est_monthly_usd=round(gib * LOG_GB_MONTHLY, 3), cost_note=f"{LOG_GB_MONTHLY}/GB-month stored; ingestion extra",
            ))
        return items

    # ── demo ───────────────────────────────────────────────────────────────────

    def demo_inventory(self, infra, scope: DiscoveryScope) -> Inventory:
        from api.cloud_providers.aws.discovery_demo import demo_inventory

        return demo_inventory(self, infra, scope)


def demo_seed(infra) -> str:
    return hashlib.sha256(f"discovery:{infra.id}".encode()).hexdigest()
