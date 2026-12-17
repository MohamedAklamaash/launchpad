"""AWS DiscoveryPort: EKS, ECS, RDS/DocumentDB/ElastiCache and ELBv2, list/describe only, per
region, with every denied read reported as data. Nothing here reads a secret, a kubeconfig, a
task definition's environment or a database credential."""
from __future__ import annotations

import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import UTC, datetime

from api.cloud_providers.discovery import (
    ACCESS_DENIED,
    ACCESS_ERROR,
    ACCESS_OK,
    ACCESS_TIMEOUT,
    CONTAINERS,
    DATABASES,
    ITEM_ACCESS_LIMITED,
    KUBERNETES,
    LOAD_BALANCERS,
    DiscoveryPort,
    DiscoveryScope,
    Inventory,
    InventoryItem,
    Section,
    SectionAccess,
    build_inventory,
)
from shared import tag_contract

logger = logging.getLogger(__name__)

SECTION_LABELS = {
    KUBERNETES: "Kubernetes clusters (EKS)",
    CONTAINERS: "Containers (ECS)",
    DATABASES: "Databases (RDS, DocumentDB, ElastiCache)",
    LOAD_BALANCERS: "Load balancers (ELBv2)",
}

# Every call the port can make, per section. These are the grants policy.json carries for
# discovery and what the dashboard lists under "Launchpad needs read access to...".
ACTIONS = {
    KUBERNETES: (
        "eks:ListClusters", "eks:DescribeCluster", "eks:ListNodegroups", "eks:DescribeNodegroup",
        "eks:ListFargateProfiles",
    ),
    CONTAINERS: ("ecs:ListClusters", "ecs:DescribeClusters"),
    DATABASES: (
        "rds:DescribeDBInstances", "rds:DescribeDBClusters",
        "elasticache:DescribeReplicationGroups", "elasticache:DescribeCacheClusters",
    ),
    LOAD_BALANCERS: ("elasticloadbalancing:DescribeLoadBalancers", "elasticloadbalancing:DescribeTags"),
}

DENIED_CODES = {"AccessDeniedException", "AccessDenied", "UnauthorizedOperation", "UnauthorizedAccess"}
# The tag contract (shared/tag_contract.py) plus the ManagedBy tag older Terraform roots set.
TAG_INFRA_KEY, TAG_MANAGED_KEY = tag_contract.required_keys("aws")
MAX_WORKERS = 8
DESCRIBE_BATCH = 100
ELB_TAG_BATCH = 20

# Approximate us-east-1 on-demand list prices of the resource just existing, per month
# (30 days), kept in step with aws/teardown/resources.json's usd_per_day where both exist.
EKS_CONTROL_PLANE_MONTHLY = 73.0
ALB_MONTHLY = 16.4
FARGATE_TASK_MONTHLY = 9.0  # 0.25 vCPU / 0.5 GB
DB_CLASS_MONTHLY = {"micro": 13.8, "small": 27.6, "medium": 55.2, "large": 110.0, "xlarge": 220.0}
CACHE_NODE_MONTHLY = {"micro": 11.4, "small": 24.0, "medium": 48.0}


def _console(region, path) -> str:
    return f"https://{region}.console.aws.amazon.com/{path}"


def _iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC).replace(microsecond=0).isoformat()
    return str(value)


def _tags(raw) -> dict:
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    return {str(t.get("Key")): str(t.get("Value")) for t in (raw or []) if isinstance(t, dict)}


def _managed(tags: dict) -> tuple[bool, str | None]:
    infra_id = tags.get(TAG_INFRA_KEY)
    managed = bool(infra_id) or tags.get(TAG_MANAGED_KEY) == tag_contract.MANAGED_VALUE or tags.get("ManagedBy") == "launchpad"
    return managed, (infra_id or None)


def _class_price(table: dict, instance_class: str | None) -> float | None:
    if not instance_class:
        return None
    size = instance_class.rsplit(".", 1)[-1]
    return table.get(size)


def _error_code(error) -> str:
    response = getattr(error, "response", None) or {}
    return str(response.get("Error", {}).get("Code") or type(error).__name__)


class _Denied(Exception):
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


class AwsDiscoveryPort(DiscoveryPort):
    provider_id = "aws"

    def section_labels(self) -> dict:
        return dict(SECTION_LABELS)

    def required_actions(self) -> tuple:
        return tuple(a for actions in ACTIONS.values() for a in actions)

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

        return session.client(service, config=Config(
            connect_timeout=5, read_timeout=min(10, max(2, int(scope.remaining_seconds()) or 2)),
            retries={"max_attempts": 2, "mode": "standard"},
        ))

    def discover(self, infra, credentials: dict, scope: DiscoveryScope) -> Inventory:
        readers = {
            KUBERNETES: self._read_eks, CONTAINERS: self._read_ecs,
            DATABASES: self._read_databases, LOAD_BALANCERS: self._read_load_balancers,
        }
        tasks = [(category, region) for region in scope.regions for category in scope.categories]
        results = {}
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            futures = {
                pool.submit(self._read_section, readers[category], credentials, region, category, scope): (category, region)
                for category, region in tasks
            }
            done, pending = wait(futures, timeout=max(scope.remaining_seconds(), 0.1))
            for future in done:
                results[futures[future]] = future.result()
            for future in pending:
                category, region = futures[future]
                future.cancel()
                results[(category, region)] = ([], SectionAccess(
                    category=category, status=ACCESS_TIMEOUT, region=region, actions=ACTIONS[category],
                    message=f"Reading {SECTION_LABELS[category]} in {region} took too long.",
                ))
        sections = []
        for category in scope.categories:
            items, access = [], []
            for region in scope.regions:
                region_items, region_access = results[(category, region)]
                items.extend(region_items)
                access.append(region_access)
            sections.append(Section(
                category=category, label=SECTION_LABELS[category], items=tuple(items), access=tuple(access),
                truncated=len(items) >= scope.max_items_per_section,
            ))
        return build_inventory(self.provider_id, infra.code, scope, sections, labels=SECTION_LABELS)

    def _read_section(self, reader, credentials, region, category, scope):
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            session = self._session(credentials, region)
            items = reader(session, region, scope)
            return items, SectionAccess(category=category, status=ACCESS_OK, region=region)
        except _Denied as e:
            return [], SectionAccess(
                category=category, status=ACCESS_DENIED, region=region, actions=ACTIONS[category],
                message=f"Your role does not allow Launchpad to list {SECTION_LABELS[category]} ({e}).",
            )
        except Exception as e:
            if not isinstance(e, ClientError | BotoCoreError):
                logger.exception("discovery: %s in %s failed", category, region)
            else:
                logger.warning("discovery: %s in %s failed: %s", category, region, _error_code(e))
            return [], SectionAccess(
                category=category, status=ACCESS_ERROR, region=region, actions=ACTIONS[category],
                message=f"Could not read {SECTION_LABELS[category]} in {region} ({_error_code(e)}).",
            )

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
            try:
                groups = list(_paginate(eks, "list_nodegroups", "nodegroups", scope, clusterName=name))
                counts["node_groups"] = len(groups)
                nodes = 0
                for group in groups[:20]:
                    detail = _call(eks.describe_nodegroup, clusterName=name, nodegroupName=group)["nodegroup"]
                    nodes += int((detail.get("scalingConfig") or {}).get("desiredSize") or 0)
                counts["nodes"] = nodes
                counts["fargate_profiles"] = len(list(_paginate(
                    eks, "list_fargate_profiles", "fargateProfileNames", scope, clusterName=name,
                )))
            except _Denied:
                pass
            items.append(InventoryItem(
                id=cluster.get("arn") or arn, kind="eks:cluster", category=KUBERNETES, name=name, region=region,
                status=cluster.get("status"), version=cluster.get("version"), created_at=_iso(cluster.get("createdAt")),
                launchpad_managed=managed, launchpad_infra_id=infra_id, console_url=console, counts=counts,
                attributes={"mode": "auto" if (cluster.get("computeConfig") or {}).get("enabled") else "standard"},
                est_monthly_usd=EKS_CONTROL_PLANE_MONTHLY, cost_note="control plane; nodes extra",
            ))
        return items

    def _read_ecs(self, session, region, scope) -> list:
        ecs = self._client(session, "ecs", scope)
        arns = list(_paginate(ecs, "list_clusters", "clusterArns", scope))
        items = []
        for start in range(0, len(arns), DESCRIBE_BATCH):
            batch = arns[start:start + DESCRIBE_BATCH]
            response = _call(ecs.describe_clusters, clusters=batch, include=["TAGS", "STATISTICS"])
            for cluster in response.get("clusters", []):
                name = cluster.get("clusterName") or cluster["clusterArn"].rsplit("/", 1)[-1]
                tags = _tags([{"Key": t.get("key"), "Value": t.get("value")} for t in cluster.get("tags", [])])
                managed, infra_id = _managed(tags)
                running = int(cluster.get("runningTasksCount") or 0)
                counts = {
                    "services": int(cluster.get("activeServicesCount") or 0), "tasks": running,
                    "container_instances": int(cluster.get("registeredContainerInstancesCount") or 0),
                }
                items.append(InventoryItem(
                    id=cluster["clusterArn"], kind="ecs:cluster", category=CONTAINERS, name=name, region=region,
                    status=cluster.get("status"), launchpad_managed=managed, launchpad_infra_id=infra_id,
                    console_url=_console(region, f"ecs/v2/clusters/{name}/services?region={region}"), counts=counts,
                    est_monthly_usd=round(running * FARGATE_TASK_MONTHLY, 2) if running else 0.0,
                    cost_note="running tasks at 0.25 vCPU / 0.5 GB; the cluster itself is free",
                ))
        return items

    def _read_databases(self, session, region, scope) -> list:
        rds = self._client(session, "rds", scope)
        items = []
        for db in _paginate(rds, "describe_db_instances", "DBInstances", scope):
            tags = _tags(db.get("TagList"))
            managed, infra_id = _managed(tags)
            ident = db["DBInstanceIdentifier"]
            items.append(InventoryItem(
                id=db.get("DBInstanceArn") or ident, kind="rds:db", category=DATABASES, name=ident, region=region,
                status=db.get("DBInstanceStatus"), version=db.get("EngineVersion"),
                created_at=_iso(db.get("InstanceCreateTime")), launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_console(region, f"rds/home?region={region}#database:id={ident};is-cluster=false"),
                attributes={k: v for k, v in {
                    "engine": db.get("Engine"), "instance_class": db.get("DBInstanceClass"),
                    "cluster": db.get("DBClusterIdentifier"),
                }.items() if v},
                est_monthly_usd=_class_price(DB_CLASS_MONTHLY, db.get("DBInstanceClass")),
                cost_note="instance only; storage and backups extra",
            ))
        for cluster in _paginate(rds, "describe_db_clusters", "DBClusters", scope):
            tags = _tags(cluster.get("TagList"))
            managed, infra_id = _managed(tags)
            ident = cluster["DBClusterIdentifier"]
            items.append(InventoryItem(
                id=cluster.get("DBClusterArn") or ident, kind="rds:cluster", category=DATABASES, name=ident,
                region=region, status=cluster.get("Status"), version=cluster.get("EngineVersion"),
                created_at=_iso(cluster.get("ClusterCreateTime")), launchpad_managed=managed,
                launchpad_infra_id=infra_id,
                console_url=_console(region, f"rds/home?region={region}#database:id={ident};is-cluster=true"),
                counts={"members": len(cluster.get("DBClusterMembers") or [])},
                attributes={"engine": str(cluster.get("Engine") or "")},
                cost_note="cluster storage and backups; instances listed separately",
            ))
        cache = self._client(session, "elasticache", scope)
        for group in _paginate(cache, "describe_replication_groups", "ReplicationGroups", scope):
            ident = group["ReplicationGroupId"]
            nodes = len(group.get("MemberClusters") or [])
            node_type = group.get("CacheNodeType")
            price = _class_price(CACHE_NODE_MONTHLY, node_type)
            items.append(InventoryItem(
                id=group.get("ARN") or ident, kind="elasticache:replicationgroup", category=DATABASES, name=ident,
                region=region, status=group.get("Status"),
                created_at=_iso(group.get("ReplicationGroupCreateTime")),
                console_url=_console(region, f"elasticache/home?region={region}#/redis/{ident}"),
                counts={"nodes": nodes},
                attributes={k: v for k, v in {"engine": "redis", "instance_class": node_type}.items() if v},
                est_monthly_usd=round(price * nodes, 2) if price is not None and nodes else None,
                cost_note="per node",
            ))
        return items

    def _read_load_balancers(self, session, region, scope) -> list:
        elb = self._client(session, "elbv2", scope)
        balancers = list(_paginate(elb, "describe_load_balancers", "LoadBalancers", scope))
        tags_by_arn = {}
        for start in range(0, len(balancers), ELB_TAG_BATCH):
            arns = [b["LoadBalancerArn"] for b in balancers[start:start + ELB_TAG_BATCH]]
            try:
                for desc in _call(elb.describe_tags, ResourceArns=arns).get("TagDescriptions", []):
                    tags_by_arn[desc["ResourceArn"]] = _tags(desc.get("Tags"))
            except _Denied:
                break
        items = []
        for lb in balancers:
            arn = lb["LoadBalancerArn"]
            managed, infra_id = _managed(tags_by_arn.get(arn, {}))
            lb_type = str(lb.get("Type") or "")
            items.append(InventoryItem(
                id=arn, kind="elasticloadbalancing:loadbalancer", category=LOAD_BALANCERS,
                name=lb.get("LoadBalancerName") or arn.rsplit("/", 2)[-2], region=region,
                status=(lb.get("State") or {}).get("Code"), created_at=_iso(lb.get("CreatedTime")),
                launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=_console(region, f"ec2/home?region={region}#LoadBalancer:loadBalancerArn={arn}"),
                attributes={k: v for k, v in {
                    "lb_type": lb_type, "scheme": lb.get("Scheme"), "dns_name": lb.get("DNSName"),
                }.items() if v},
                est_monthly_usd=ALB_MONTHLY if lb_type in ("application", "network") else None,
                cost_note="hourly charge; capacity units extra",
            ))
        return items

    # ── demo ───────────────────────────────────────────────────────────────────

    def demo_inventory(self, infra, scope: DiscoveryScope) -> Inventory:
        from api.common import naming
        from api.mock.aws_fixtures import resolve_region
        from api.models.database import Database
        from api.models.environment import Environment
        from shared.cloud_catalog import KUBERNETES as K8S_KIND
        from shared.cloud_catalog import compute_kind

        region = scope.regions[0] if scope.regions else resolve_region(infra)
        account = str(infra.code or "000000000000")
        seed = hashlib.sha256(f"discovery:{infra.id}".encode()).hexdigest()
        pick = int(seed[:8], 16)
        suffix = seed[8:14]
        env_name = naming.environment_name(infra.id)
        env = Environment.objects.filter(infrastructure=infra).first()
        active = env is not None and env.status == "ACTIVE"
        created = infra.created_at.astimezone(UTC).replace(microsecond=0).isoformat() if infra.created_at else None
        infra_id = str(infra.id)
        kind = compute_kind(infra.compute_type)

        teams = ("payments", "search", "data-platform", "identity", "checkout", "analytics")
        team = teams[pick % len(teams)]
        other = teams[(pick // 7 + 1) % len(teams)]
        if other == team:
            other = teams[(pick + 2) % len(teams)]
        old = "2024-05-14T09:12:00+00:00"
        older = "2023-11-02T16:40:00+00:00"

        k8s = [InventoryItem(
            id=f"arn:aws:eks:{region}:{account}:cluster/{team}-prod", kind="eks:cluster", category=KUBERNETES,
            name=f"{team}-prod", region=region, status="ACTIVE", version="1.31", created_at=old,
            console_url=_console(region, f"eks/home?region={region}#/clusters/{team}-prod"),
            counts={"nodes": 3 + pick % 4, "node_groups": 1 + pick % 2, "fargate_profiles": 0},
            attributes={"mode": "standard"}, est_monthly_usd=EKS_CONTROL_PLANE_MONTHLY,
            cost_note="control plane; nodes extra",
        )]
        if active and kind == K8S_KIND:
            k8s.append(InventoryItem(
                id=f"arn:aws:eks:{region}:{account}:cluster/{env_name}", kind="eks:cluster", category=KUBERNETES,
                name=env_name, region=region, status="ACTIVE", version="1.31", created_at=created,
                launchpad_managed=True, launchpad_infra_id=infra_id,
                console_url=_console(region, f"eks/home?region={region}#/clusters/{env_name}"),
                counts={"nodes": 2, "node_groups": 1, "fargate_profiles": 0}, attributes={"mode": "auto"},
                est_monthly_usd=EKS_CONTROL_PLANE_MONTHLY, cost_note="control plane; nodes extra",
            ))

        containers = [InventoryItem(
            id=f"arn:aws:ecs:{region}:{account}:cluster/{other}-legacy", kind="ecs:cluster", category=CONTAINERS,
            name=f"{other}-legacy", region=region, status="ACTIVE", created_at=older,
            console_url=_console(region, f"ecs/v2/clusters/{other}-legacy/services?region={region}"),
            counts={"services": 2 + pick % 3, "tasks": 4 + pick % 5, "container_instances": 0},
            est_monthly_usd=round((4 + pick % 5) * FARGATE_TASK_MONTHLY, 2),
            cost_note="running tasks at 0.25 vCPU / 0.5 GB; the cluster itself is free",
        )]
        if active and kind != K8S_KIND and env.cluster_arn and ":ecs:" in env.cluster_arn:
            containers.append(InventoryItem(
                id=env.cluster_arn, kind="ecs:cluster", category=CONTAINERS, name=env_name, region=region,
                status="ACTIVE", created_at=created, launchpad_managed=True, launchpad_infra_id=infra_id,
                console_url=_console(region, f"ecs/v2/clusters/{env_name}/services?region={region}"),
                counts={"services": 1, "tasks": 1, "container_instances": 0},
                est_monthly_usd=FARGATE_TASK_MONTHLY,
                cost_note="running tasks at 0.25 vCPU / 0.5 GB; the cluster itself is free",
            ))

        databases = [
            InventoryItem(
                id=f"arn:aws:rds:{region}:{account}:db:{team}-orders", kind="rds:db", category=DATABASES,
                name=f"{team}-orders", region=region, status="available", version="16.4", created_at=old,
                console_url=_console(region, f"rds/home?region={region}#database:id={team}-orders;is-cluster=false"),
                attributes={"engine": "postgres", "instance_class": "db.r6g.large"},
                est_monthly_usd=DB_CLASS_MONTHLY["large"], cost_note="instance only; storage and backups extra",
            ),
            InventoryItem(
                id=f"arn:aws:elasticache:{region}:{account}:replicationgroup:{other}-sessions",
                kind="elasticache:replicationgroup", category=DATABASES, name=f"{other}-sessions", region=region,
                status="available", created_at=older,
                console_url=_console(region, f"elasticache/home?region={region}#/redis/{other}-sessions"),
                counts={"nodes": 2}, attributes={"engine": "redis", "instance_class": "cache.t4g.small"},
                est_monthly_usd=round(CACHE_NODE_MONTHLY["small"] * 2, 2), cost_note="per node",
            ),
        ]
        if env is not None:
            for db in Database.objects.filter(environment=env).exclude(status="DELETED").order_by("created_at"):
                name = f"lp-{db.name}-{suffix}"
                is_cache = db.engine == "redis"
                databases.append(InventoryItem(
                    id=(f"arn:aws:elasticache:{region}:{account}:replicationgroup:{name}" if is_cache
                        else f"arn:aws:rds:{region}:{account}:db:{name}"),
                    kind="elasticache:replicationgroup" if is_cache else "rds:db", category=DATABASES, name=name,
                    region=region, status="available" if db.status == "ACTIVE" else db.status.lower(),
                    version=db.engine_version,
                    created_at=db.created_at.astimezone(UTC).replace(microsecond=0).isoformat(),
                    launchpad_managed=True, launchpad_infra_id=infra_id,
                    console_url=_console(region, (f"elasticache/home?region={region}#/redis/{name}" if is_cache
                                                  else f"rds/home?region={region}#database:id={name};is-cluster=false")),
                    attributes={"engine": db.engine, "instance_class": db.instance_class},
                    est_monthly_usd=_class_price(CACHE_NODE_MONTHLY if is_cache else DB_CLASS_MONTHLY, db.instance_class),
                    cost_note="per node" if is_cache else "instance only; storage and backups extra",
                ))

        lbs = [InventoryItem(
            id=f"arn:aws:elasticloadbalancing:{region}:{account}:loadbalancer/app/{other}-legacy-alb/{seed[14:30]}",
            kind="elasticloadbalancing:loadbalancer", category=LOAD_BALANCERS, name=f"{other}-legacy-alb",
            region=region, status="active", created_at=older,
            console_url=_console(region, f"ec2/home?region={region}#LoadBalancers:search={other}-legacy-alb"),
            attributes={"lb_type": "application", "scheme": "internet-facing",
                        "dns_name": f"{other}-legacy-alb-{int(seed[30:38], 16) % 10**9}.{region}.elb.amazonaws.com"},
            est_monthly_usd=ALB_MONTHLY, cost_note="hourly charge; capacity units extra",
        )]
        if active and env.alb_dns and ".elb." in env.alb_dns:
            lb_name = env.alb_dns.split(".")[0].rsplit("-", 1)[0]
            lbs.append(InventoryItem(
                id=f"arn:aws:elasticloadbalancing:{region}:{account}:loadbalancer/app/{lb_name}/{seed[38:54]}",
                kind="elasticloadbalancing:loadbalancer", category=LOAD_BALANCERS, name=lb_name, region=region,
                status="active", created_at=created, launchpad_managed=True, launchpad_infra_id=infra_id,
                console_url=_console(region, f"ec2/home?region={region}#LoadBalancers:search={lb_name}"),
                attributes={"lb_type": "application", "scheme": "internet-facing", "dns_name": env.alb_dns},
                est_monthly_usd=ALB_MONTHLY, cost_note="hourly charge; capacity units extra",
            ))

        def ok(category):
            return tuple(SectionAccess(category=category, status=ACCESS_OK, region=r) for r in (scope.regions or (region,)))

        rows = {KUBERNETES: k8s, CONTAINERS: containers, DATABASES: databases, LOAD_BALANCERS: lbs}
        sections = [
            Section(category=c, label=SECTION_LABELS[c], items=tuple(rows[c]), access=ok(c))
            for c in scope.categories
        ]
        return build_inventory(self.provider_id, account, scope, sections, labels=SECTION_LABELS, simulated=True)
