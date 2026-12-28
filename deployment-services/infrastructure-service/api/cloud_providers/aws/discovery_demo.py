"""The AWS demo inventory: a realistic, deterministic, clearly simulated account for demo
deployments and `is_mock` infrastructures. Two existing VPCs (a tidy production one and a default
"legacy" one with the usual leaks: an idle NAT gateway, an unattached address and volume, a
security group open to the world, a stopped instance, a public bucket) plus the rows Launchpad's
own active environment would create. Everything derives from hashes of the full infrastructure id
(never a UUID prefix); nothing is read from a cloud account."""
from __future__ import annotations

import hashlib
from datetime import UTC

from api.cloud_providers import discovery as d
from api.cloud_providers.discovery import (
    ACCESS_OK,
    CDN,
    COMPUTE,
    CONTAINERS,
    DATABASES,
    DNS,
    GLOBAL,
    IDENTITY,
    KUBERNETES,
    LOAD_BALANCERS,
    NETWORKS,
    OBSERVABILITY,
    REGISTRIES,
    STORAGE,
    DiscoveryScope,
    Inventory,
    InventoryItem,
    Section,
    SectionAccess,
    build_inventory,
)

OLD = "2024-05-14T09:12:00+00:00"
OLDER = "2023-11-02T16:40:00+00:00"
TEAMS = ("payments", "search", "data-platform", "identity", "checkout", "analytics")


def demo_inventory(port, infra, scope: DiscoveryScope) -> Inventory:
    from api.cloud_providers.aws import discovery as aws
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

    team = TEAMS[pick % len(TEAMS)]
    other = TEAMS[(pick // 7 + 1) % len(TEAMS)]
    if other == team:
        other = TEAMS[(pick + 2) % len(TEAMS)]

    def hexid(prefix, slot, length=17):
        return f"{prefix}-{hashlib.sha256(f'{seed}:{slot}'.encode()).hexdigest()[:length]}"

    def vpc_console(fragment):
        return aws._vpc_console(region, fragment)

    def ec2_console(fragment):
        return aws._ec2_console(region, fragment)

    def console(path):
        return aws._console(region, path)

    zone_a, zone_b = f"{region}a", f"{region}b"
    prod_vpc, legacy_vpc = hexid("vpc", "prod"), hexid("vpc", "legacy")
    prod_pub_a, prod_pub_b = hexid("subnet", "prod-pub-a"), hexid("subnet", "prod-pub-b")
    prod_priv_a, prod_priv_b = hexid("subnet", "prod-priv-a"), hexid("subnet", "prod-priv-b")
    legacy_sub = hexid("subnet", "legacy")
    prod_rt_pub, prod_rt_priv, legacy_rt = hexid("rtb", "prod-pub"), hexid("rtb", "prod-priv"), hexid("rtb", "legacy")
    prod_igw, legacy_igw = hexid("igw", "prod"), hexid("igw", "legacy")
    prod_nat, legacy_nat = hexid("nat", "prod"), hexid("nat", "legacy")
    alb_sg, app_sg, db_sg, ssh_sg = hexid("sg", "alb"), hexid("sg", "app"), hexid("sg", "db"), hexid("sg", "ssh")
    nat_eip, loose_eip = hexid("eipalloc", "nat"), hexid("eipalloc", "loose")
    bastion, stopped = hexid("i", "bastion"), hexid("i", "stopped")
    worker_1, worker_2 = hexid("i", "worker-1"), hexid("i", "worker-2")
    stopped_vol, loose_vol = hexid("vol", "stopped"), hexid("vol", "loose")
    prod_tags = {"Name": f"{team}-prod", "team": team, "env": "prod"}

    def tagged(name, **extra):
        return {"Name": name, "team": team, **extra}

    # ── networks ────────────────────────────────────────────────────────────────
    networks = [
        InventoryItem(
            id=prod_vpc, kind="ec2:vpc", category=NETWORKS, name=f"{team}-prod", region=region, status="available",
            console_url=vpc_console(f"VpcDetails:VpcId={prod_vpc}"), counts={"subnets": 4, "public_subnets": 2, "flow_logs": 1},
            attributes={"cidr": "10.0.0.0/16", "default": "no", "tenancy": "default", "flow_logs": "cloud-watch-logs"},
            tags=prod_tags, est_monthly_usd=0.0, cost_note="free once its NAT gateway, endpoints and IPs are gone",
        ),
        InventoryItem(
            id=legacy_vpc, kind="ec2:vpc", category=NETWORKS, name=legacy_vpc, region=region, status="available",
            console_url=vpc_console(f"VpcDetails:VpcId={legacy_vpc}"), counts={"subnets": 1, "public_subnets": 1, "flow_logs": 0},
            attributes={"cidr": "172.31.0.0/16", "default": "yes", "tenancy": "default", "flow_logs": "none"},
            flags=(d.FLAG_NO_FLOW_LOGS, d.FLAG_UNTAGGED), est_monthly_usd=0.0,
            cost_note="free once its NAT gateway, endpoints and IPs are gone",
        ),
    ]
    for subnet_id, name, cidr, zone, public, rt, free in (
        (prod_pub_a, f"{team}-prod-public-a", "10.0.0.0/24", zone_a, True, prod_rt_pub, 243),
        (prod_pub_b, f"{team}-prod-public-b", "10.0.1.0/24", zone_b, True, prod_rt_pub, 247),
        (prod_priv_a, f"{team}-prod-private-a", "10.0.10.0/24", zone_a, False, prod_rt_priv, 221),
        (prod_priv_b, f"{team}-prod-private-b", "10.0.11.0/24", zone_b, False, prod_rt_priv, 229),
        (legacy_sub, legacy_sub, "172.31.0.0/20", zone_a, True, legacy_rt, 4087),
    ):
        legacy = subnet_id == legacy_sub
        networks.append(InventoryItem(
            id=subnet_id, kind="ec2:subnet", category=NETWORKS, name=name, region=region, status="available",
            console_url=vpc_console(f"SubnetDetails:subnetId={subnet_id}"), counts={"free_ips": free},
            attributes={"cidr": cidr, "zone": zone, "exposure": "public" if public else "private",
                        "auto_public_ip": "yes" if legacy else "no", "route_table": rt},
            relations={d.REL_NETWORK: (legacy_vpc if legacy else prod_vpc,)},
            tags={} if legacy else tagged(name), flags=((d.FLAG_PUBLIC_SUBNET,) if public else ()) + ((d.FLAG_UNTAGGED,) if legacy else ()),
            est_monthly_usd=0.0,
        ))
    networks += [
        InventoryItem(
            id=prod_rt_pub, kind="ec2:route-table", category=NETWORKS, name=f"{team}-prod-public", region=region, status="associated",
            console_url=vpc_console(f"RouteTableDetails:RouteTableId={prod_rt_pub}"), counts={"routes": 2, "subnets": 2},
            attributes={"exposure": "public"}, relations={d.REL_NETWORK: (prod_vpc,), d.REL_SUBNET: (prod_pub_a, prod_pub_b)},
            details={"routes": [{"destination": "10.0.0.0/16", "target": "local", "state": "active"},
                                {"destination": "0.0.0.0/0", "target": prod_igw, "state": "active"}]},
            tags=tagged(f"{team}-prod-public"), est_monthly_usd=0.0,
        ),
        InventoryItem(
            id=prod_rt_priv, kind="ec2:route-table", category=NETWORKS, name=f"{team}-prod-private", region=region, status="associated",
            console_url=vpc_console(f"RouteTableDetails:RouteTableId={prod_rt_priv}"), counts={"routes": 3, "subnets": 2},
            attributes={"exposure": "private"}, relations={d.REL_NETWORK: (prod_vpc,), d.REL_SUBNET: (prod_priv_a, prod_priv_b)},
            details={"routes": [{"destination": "10.0.0.0/16", "target": "local", "state": "active"},
                                {"destination": "0.0.0.0/0", "target": prod_nat, "state": "active"},
                                {"destination": "pl-s3", "target": hexid("vpce", "s3"), "state": "active"}]},
            tags=tagged(f"{team}-prod-private"), est_monthly_usd=0.0,
        ),
        InventoryItem(
            id=legacy_rt, kind="ec2:route-table", category=NETWORKS, name=legacy_rt, region=region, status="main",
            console_url=vpc_console(f"RouteTableDetails:RouteTableId={legacy_rt}"), counts={"routes": 2, "subnets": 0},
            attributes={"exposure": "public"}, relations={d.REL_NETWORK: (legacy_vpc,)},
            details={"routes": [{"destination": "172.31.0.0/16", "target": "local", "state": "active"},
                                {"destination": "0.0.0.0/0", "target": legacy_igw, "state": "active"}]},
            est_monthly_usd=0.0,
        ),
        InventoryItem(
            id=prod_igw, kind="ec2:internet-gateway", category=NETWORKS, name=f"{team}-prod-igw", region=region, status="available",
            console_url=vpc_console(f"InternetGateway:internetGatewayId={prod_igw}"), relations={d.REL_NETWORK: (prod_vpc,)},
            tags=tagged(f"{team}-prod-igw"), est_monthly_usd=0.0,
        ),
        InventoryItem(
            id=legacy_igw, kind="ec2:internet-gateway", category=NETWORKS, name=legacy_igw, region=region, status="available",
            console_url=vpc_console(f"InternetGateway:internetGatewayId={legacy_igw}"), relations={d.REL_NETWORK: (legacy_vpc,)},
            est_monthly_usd=0.0,
        ),
        InventoryItem(
            id=prod_nat, kind="ec2:natgateway", category=NETWORKS, name=f"{team}-prod-nat-a", region=region, status="available",
            created_at=OLD, console_url=vpc_console(f"NatGatewayDetails:natGatewayId={prod_nat}"),
            attributes={"connectivity": "public", "public_ip": f"52.{pick % 200 + 10}.{pick // 256 % 250}.17", "allocation": nat_eip},
            relations={d.REL_NETWORK: (prod_vpc,), d.REL_SUBNET: (prod_pub_a,)}, tags=tagged(f"{team}-prod-nat-a"),
            est_monthly_usd=32.4, cost_note="0.045/hour plus 0.045/GB processed",
        ),
        InventoryItem(
            id=legacy_nat, kind="ec2:natgateway", category=NETWORKS, name=legacy_nat, region=region, status="available",
            created_at=OLDER, console_url=vpc_console(f"NatGatewayDetails:natGatewayId={legacy_nat}"),
            attributes={"connectivity": "public", "public_ip": f"3.{pick % 120 + 10}.{pick // 512 % 250}.201"},
            relations={d.REL_NETWORK: (legacy_vpc,), d.REL_SUBNET: (legacy_sub,)}, flags=(d.FLAG_IDLE_NAT, d.FLAG_UNTAGGED),
            est_monthly_usd=32.4, cost_note="0.045/hour plus 0.045/GB processed",
        ),
        InventoryItem(
            id=hexid("vpce", "s3"), kind="ec2:vpc-endpoint", category=NETWORKS, name="s3", region=region, status="available",
            created_at=OLD, console_url=vpc_console(f"EndpointDetails:vpcEndpointId={hexid('vpce', 's3')}"),
            attributes={"endpoint_type": "Gateway", "service": f"com.amazonaws.{region}.s3"},
            relations={d.REL_NETWORK: (prod_vpc,)}, tags=tagged("s3"), est_monthly_usd=0.0,
            cost_note="interface endpoint 0.01/hour per AZ; gateway endpoints free",
        ),
        InventoryItem(
            id=hexid("vpce", "ecr"), kind="ec2:vpc-endpoint", category=NETWORKS, name="ecr.api", region=region, status="available",
            created_at=OLD, console_url=vpc_console(f"EndpointDetails:vpcEndpointId={hexid('vpce', 'ecr')}"),
            attributes={"endpoint_type": "Interface", "service": f"com.amazonaws.{region}.ecr.api"},
            relations={d.REL_NETWORK: (prod_vpc,), d.REL_SUBNET: (prod_priv_a, prod_priv_b), d.REL_FIREWALL: (app_sg,)},
            tags=tagged("ecr.api"), est_monthly_usd=14.4, cost_note="interface endpoint 0.01/hour per AZ; gateway endpoints free",
        ),
        InventoryItem(
            id=alb_sg, kind="ec2:security-group", category=NETWORKS, name=f"{team}-alb", region=region, status="web only",
            console_url=ec2_console(f"SecurityGroup:groupId={alb_sg}"), counts={"inbound_rules": 2, "outbound_rules": 1},
            attributes={"description": "Internet-facing load balancer"}, relations={d.REL_NETWORK: (prod_vpc,)},
            details={"inbound": [{"protocol": "tcp", "ports": "443", "source": "0.0.0.0/0"},
                                 {"protocol": "tcp", "ports": "80", "source": "0.0.0.0/0"}],
                     "outbound": [{"protocol": "all", "ports": "all", "source": "0.0.0.0/0"}]},
            tags=tagged(f"{team}-alb"), flags=(d.FLAG_OPEN_WEB,), est_monthly_usd=0.0,
        ),
        InventoryItem(
            id=app_sg, kind="ec2:security-group", category=NETWORKS, name=f"{team}-app", region=region, status="restricted",
            console_url=ec2_console(f"SecurityGroup:groupId={app_sg}"), counts={"inbound_rules": 1, "outbound_rules": 1},
            attributes={"description": "Application tasks"}, relations={d.REL_NETWORK: (prod_vpc,)},
            details={"inbound": [{"protocol": "tcp", "ports": "8080", "source": alb_sg}],
                     "outbound": [{"protocol": "all", "ports": "all", "source": "0.0.0.0/0"}]},
            tags=tagged(f"{team}-app"), est_monthly_usd=0.0,
        ),
        InventoryItem(
            id=db_sg, kind="ec2:security-group", category=NETWORKS, name=f"{team}-db", region=region, status="restricted",
            console_url=ec2_console(f"SecurityGroup:groupId={db_sg}"), counts={"inbound_rules": 1, "outbound_rules": 1},
            attributes={"description": "Databases"}, relations={d.REL_NETWORK: (prod_vpc,)},
            details={"inbound": [{"protocol": "tcp", "ports": "5432", "source": app_sg}],
                     "outbound": [{"protocol": "all", "ports": "all", "source": "0.0.0.0/0"}]},
            tags=tagged(f"{team}-db"), est_monthly_usd=0.0,
        ),
        InventoryItem(
            id=ssh_sg, kind="ec2:security-group", category=NETWORKS, name="launch-wizard-3", region=region, status="open to the world",
            console_url=ec2_console(f"SecurityGroup:groupId={ssh_sg}"), counts={"inbound_rules": 2, "outbound_rules": 1},
            attributes={"description": "launch-wizard-3 created 2023-11-02"}, relations={d.REL_NETWORK: (legacy_vpc,)},
            details={"inbound": [{"protocol": "tcp", "ports": "22", "source": "0.0.0.0/0"},
                                 {"protocol": "tcp", "ports": "3306", "source": "0.0.0.0/0"}],
                     "outbound": [{"protocol": "all", "ports": "all", "source": "0.0.0.0/0"}]},
            flags=(d.FLAG_OPEN_TO_WORLD, d.FLAG_UNTAGGED), est_monthly_usd=0.0,
        ),
        InventoryItem(
            id=hexid("acl", "prod"), kind="ec2:network-acl", category=NETWORKS, name=f"{team}-prod-default", region=region, status="default",
            console_url=vpc_console(f"NetworkAclDetails:networkAclId={hexid('acl', 'prod')}"), counts={"entries": 4, "subnets": 4},
            relations={d.REL_NETWORK: (prod_vpc,), d.REL_SUBNET: (prod_pub_a, prod_pub_b, prod_priv_a, prod_priv_b)},
            details={"entries": [{"rule": 100, "direction": "inbound", "protocol": "all", "action": "allow", "source": "0.0.0.0/0", "ports": "all"},
                                 {"rule": 32767, "direction": "inbound", "protocol": "all", "action": "deny", "source": "0.0.0.0/0", "ports": "all"},
                                 {"rule": 100, "direction": "outbound", "protocol": "all", "action": "allow", "source": "0.0.0.0/0", "ports": "all"},
                                 {"rule": 32767, "direction": "outbound", "protocol": "all", "action": "deny", "source": "0.0.0.0/0", "ports": "all"}]},
            tags=tagged(f"{team}-prod-default"), est_monthly_usd=0.0,
        ),
        InventoryItem(
            id=nat_eip, kind="ec2:elastic-ip", category=NETWORKS, name=f"{team}-prod-nat-a", region=region, status="attached",
            console_url=ec2_console(f"ElasticIpDetails:AllocationId={nat_eip}"),
            attributes={"public_ip": f"52.{pick % 200 + 10}.{pick // 256 % 250}.17", "attached_to": hexid("eni", "nat")},
            relations={d.REL_PARENT: (hexid("eni", "nat"),)}, tags=tagged(f"{team}-prod-nat-a"),
            est_monthly_usd=3.6, cost_note="public IPv4 0.005/hour, attached or not",
        ),
        InventoryItem(
            id=loose_eip, kind="ec2:elastic-ip", category=NETWORKS, name=f"18.{pick % 220 + 10}.{pick // 128 % 250}.44", region=region,
            status="unattached", console_url=ec2_console(f"ElasticIpDetails:AllocationId={loose_eip}"),
            attributes={"public_ip": f"18.{pick % 220 + 10}.{pick // 128 % 250}.44"}, flags=(d.FLAG_UNATTACHED_IP, d.FLAG_UNTAGGED),
            est_monthly_usd=3.6, cost_note="public IPv4 0.005/hour, attached or not",
        ),
    ]

    # ── compute ─────────────────────────────────────────────────────────────────
    compute = [
        InventoryItem(
            id=worker_1, kind="ec2:instance", category=COMPUTE, name=f"{team}-worker-1", region=region, status="running", created_at=OLD,
            console_url=ec2_console(f"InstanceDetails:instanceId={worker_1}"), counts={"volumes": 1},
            attributes={"instance_type": "m6i.large", "zone": zone_a, "internal_ip": "10.0.10.24", "platform": "Linux/UNIX",
                        "architecture": "x86_64", "instance_profile": f"{team}-worker", "lifecycle": "on-demand"},
            relations={d.REL_NETWORK: (prod_vpc,), d.REL_SUBNET: (prod_priv_a,), d.REL_FIREWALL: (app_sg,)},
            details={"volumes": [{"id": hexid("vol", "w1")}]}, tags=tagged(f"{team}-worker-1", env="prod"),
            est_monthly_usd=70.08, cost_note="on-demand instance hours; storage and data transfer extra",
        ),
        InventoryItem(
            id=worker_2, kind="ec2:instance", category=COMPUTE, name=f"{team}-worker-2", region=region, status="running", created_at=OLD,
            console_url=ec2_console(f"InstanceDetails:instanceId={worker_2}"), counts={"volumes": 1},
            attributes={"instance_type": "m6i.large", "zone": zone_b, "internal_ip": "10.0.11.31", "platform": "Linux/UNIX",
                        "architecture": "x86_64", "instance_profile": f"{team}-worker", "lifecycle": "on-demand"},
            relations={d.REL_NETWORK: (prod_vpc,), d.REL_SUBNET: (prod_priv_b,), d.REL_FIREWALL: (app_sg,)},
            details={"volumes": [{"id": hexid("vol", "w2")}]}, tags=tagged(f"{team}-worker-2", env="prod"),
            est_monthly_usd=70.08, cost_note="on-demand instance hours; storage and data transfer extra",
        ),
        InventoryItem(
            id=bastion, kind="ec2:instance", category=COMPUTE, name="bastion", region=region, status="running", created_at=OLDER,
            console_url=ec2_console(f"InstanceDetails:instanceId={bastion}"), counts={"volumes": 1},
            attributes={"instance_type": "t3.micro", "zone": zone_a, "internal_ip": "172.31.4.12",
                        "public_ip": f"3.{pick % 120 + 10}.{pick // 64 % 250}.88", "platform": "Linux/UNIX", "architecture": "x86_64",
                        "key_pair": "ops-2023", "lifecycle": "on-demand"},
            relations={d.REL_NETWORK: (legacy_vpc,), d.REL_SUBNET: (legacy_sub,), d.REL_FIREWALL: (ssh_sg,)},
            details={"volumes": [{"id": hexid("vol", "bastion")}]}, tags={"Name": "bastion"}, flags=(d.FLAG_PUBLIC_INSTANCE,),
            est_monthly_usd=7.59, cost_note="on-demand instance hours; storage and data transfer extra",
        ),
        InventoryItem(
            id=stopped, kind="ec2:instance", category=COMPUTE, name=stopped, region=region, status="stopped", created_at=OLDER,
            console_url=ec2_console(f"InstanceDetails:instanceId={stopped}"), counts={"volumes": 1, "volume_gib": 100},
            attributes={"instance_type": "t3.large", "zone": zone_a, "internal_ip": "172.31.9.201", "platform": "Linux/UNIX",
                        "architecture": "x86_64", "lifecycle": "on-demand"},
            relations={d.REL_NETWORK: (legacy_vpc,), d.REL_SUBNET: (legacy_sub,), d.REL_FIREWALL: (ssh_sg,)},
            details={"volumes": [{"id": stopped_vol}]}, flags=(d.FLAG_STOPPED_WITH_VOLUMES, d.FLAG_UNTAGGED),
            est_monthly_usd=0.0, cost_note="stopped: no instance hours, volumes still bill",
        ),
        InventoryItem(
            id=f"arn:aws:autoscaling:{region}:{account}:autoScalingGroup:{seed[20:56]}:autoScalingGroupName/{team}-workers",
            kind="autoscaling:group", category=COMPUTE, name=f"{team}-workers", region=region, status="healthy", created_at=OLD,
            console_url=ec2_console(f"AutoScalingGroupDetails:id={team}-workers;view=details"),
            counts={"instances": 2, "healthy": 2, "min": 2, "max": 6, "desired": 2},
            attributes={"launch_template": f"{team}-worker", "zones": f"{zone_a}, {zone_b}", "health_check": "EC2"},
            relations={d.REL_SUBNET: (prod_priv_a, prod_priv_b)},
            details={"instances": [{"id": worker_1, "state": "InService", "health": "Healthy", "type": "m6i.large"},
                                   {"id": worker_2, "state": "InService", "health": "Healthy", "type": "m6i.large"}]},
            tags=tagged(f"{team}-workers"), est_monthly_usd=0.0, cost_note="free; its instances are listed and priced separately",
        ),
    ]

    # ── the four core sections, as before, now linked into the production network ──
    k8s = [InventoryItem(
        id=f"arn:aws:eks:{region}:{account}:cluster/{team}-prod", kind="eks:cluster", category=KUBERNETES,
        name=f"{team}-prod", region=region, status="ACTIVE", version="1.31", created_at=OLD,
        console_url=console(f"eks/home?region={region}#/clusters/{team}-prod"),
        counts={"nodes": 3 + pick % 4, "node_groups": 1 + pick % 2, "fargate_profiles": 0},
        attributes={"mode": "standard", "endpoint_access": "public and private", "control_plane_logs": "api, audit",
                    "support_ends": aws.EKS_STANDARD_SUPPORT_END["1.31"]},
        relations={d.REL_NETWORK: (prod_vpc,), d.REL_SUBNET: (prod_priv_a, prod_priv_b), d.REL_FIREWALL: (app_sg,)},
        details={"node_groups": [{"name": "general", "status": "ACTIVE", "desired": 3 + pick % 4, "min": 2, "max": 8,
                                  "instance_types": "m6i.large", "version": "1.31", "capacity": "ON_DEMAND"}]},
        tags=tagged(f"{team}-prod"), flags=(d.FLAG_EOL_VERSION, d.FLAG_INTERNET_FACING),
        est_monthly_usd=aws.EKS_CONTROL_PLANE_MONTHLY, cost_note="control plane; nodes extra",
    )]
    if active and kind == K8S_KIND:
        k8s.append(InventoryItem(
            id=f"arn:aws:eks:{region}:{account}:cluster/{env_name}", kind="eks:cluster", category=KUBERNETES,
            name=env_name, region=region, status="ACTIVE", version="1.31", created_at=created,
            launchpad_managed=True, launchpad_infra_id=infra_id,
            console_url=console(f"eks/home?region={region}#/clusters/{env_name}"),
            counts={"nodes": 2, "node_groups": 1, "fargate_profiles": 0}, attributes={"mode": "auto"},
            est_monthly_usd=aws.EKS_CONTROL_PLANE_MONTHLY, cost_note="control plane; nodes extra",
        ))

    containers = [InventoryItem(
        id=f"arn:aws:ecs:{region}:{account}:cluster/{other}-legacy", kind="ecs:cluster", category=CONTAINERS,
        name=f"{other}-legacy", region=region, status="ACTIVE", created_at=OLDER,
        console_url=console(f"ecs/v2/clusters/{other}-legacy/services?region={region}"),
        counts={"services": 2 + pick % 3, "tasks": 4 + pick % 5, "container_instances": 0},
        attributes={"capacity_providers": "FARGATE, FARGATE_SPOT"}, tags={"Name": f"{other}-legacy"},
        est_monthly_usd=round((4 + pick % 5) * aws.FARGATE_TASK_MONTHLY, 2),
        cost_note="running tasks at 0.25 vCPU / 0.5 GB; the cluster itself is free",
    )]
    if active and kind != K8S_KIND and env.cluster_arn and ":ecs:" in env.cluster_arn:
        containers.append(InventoryItem(
            id=env.cluster_arn, kind="ecs:cluster", category=CONTAINERS, name=env_name, region=region,
            status="ACTIVE", created_at=created, launchpad_managed=True, launchpad_infra_id=infra_id,
            console_url=console(f"ecs/v2/clusters/{env_name}/services?region={region}"),
            counts={"services": 1, "tasks": 1, "container_instances": 0},
            est_monthly_usd=aws.FARGATE_TASK_MONTHLY,
            cost_note="running tasks at 0.25 vCPU / 0.5 GB; the cluster itself is free",
        ))

    databases = [
        InventoryItem(
            id=f"arn:aws:rds:{region}:{account}:db:{team}-orders", kind="rds:db", category=DATABASES,
            name=f"{team}-orders", region=region, status="available", version="16.4", created_at=OLD,
            console_url=console(f"rds/home?region={region}#database:id={team}-orders;is-cluster=false"),
            counts={"backup_days": 7, "storage_gib": 200},
            attributes={"engine": "postgres", "instance_class": "db.r6g.large", "multi_az": "yes", "encrypted": "yes",
                        "publicly_accessible": "no", "storage_type": "gp3", "zone": zone_a, "deletion_protection": "yes"},
            relations={d.REL_NETWORK: (prod_vpc,), d.REL_SUBNET: (prod_priv_a, prod_priv_b), d.REL_FIREWALL: (db_sg,)},
            tags=tagged(f"{team}-orders", env="prod"),
            est_monthly_usd=aws.DB_CLASS_MONTHLY["large"], cost_note="instance only; storage and backups extra",
        ),
        InventoryItem(
            id=f"arn:aws:rds:{region}:{account}:db:legacy-reporting", kind="rds:db", category=DATABASES,
            name="legacy-reporting", region=region, status="available", version="13.15", created_at=OLDER,
            console_url=console(f"rds/home?region={region}#database:id=legacy-reporting;is-cluster=false"),
            counts={"backup_days": 0, "storage_gib": 50},
            attributes={"engine": "postgres", "instance_class": "db.t3.medium", "multi_az": "no", "encrypted": "no",
                        "publicly_accessible": "yes", "storage_type": "gp2", "zone": zone_a, "deletion_protection": "no",
                        "support_ends": aws.RDS_STANDARD_SUPPORT_END["postgres"]["13"]},
            relations={d.REL_NETWORK: (legacy_vpc,), d.REL_SUBNET: (legacy_sub,), d.REL_FIREWALL: (ssh_sg,)},
            flags=(d.FLAG_PUBLIC_DATABASE, d.FLAG_UNENCRYPTED, d.FLAG_NO_BACKUPS, d.FLAG_SINGLE_AZ, d.FLAG_EOL_VERSION, d.FLAG_UNTAGGED),
            est_monthly_usd=aws.DB_CLASS_MONTHLY["medium"], cost_note="instance only; storage and backups extra",
        ),
        InventoryItem(
            id=f"arn:aws:elasticache:{region}:{account}:replicationgroup:{other}-sessions",
            kind="elasticache:replicationgroup", category=DATABASES, name=f"{other}-sessions", region=region,
            status="available", created_at=OLDER,
            console_url=console(f"elasticache/home?region={region}#/redis/{other}-sessions"),
            counts={"nodes": 2}, attributes={"engine": "redis", "instance_class": "cache.t4g.small", "multi_az": "enabled", "encrypted": "yes"},
            est_monthly_usd=round(aws.CACHE_NODE_MONTHLY["small"] * 2, 2), cost_note="per node",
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
                console_url=console(f"elasticache/home?region={region}#/redis/{name}" if is_cache
                                    else f"rds/home?region={region}#database:id={name};is-cluster=false"),
                attributes={"engine": db.engine, "instance_class": db.instance_class, "encrypted": "yes", "publicly_accessible": "no"},
                est_monthly_usd=aws._class_price(aws.CACHE_NODE_MONTHLY if is_cache else aws.DB_CLASS_MONTHLY, db.instance_class),
                cost_note="per node" if is_cache else "instance only; storage and backups extra",
            ))

    legacy_alb_dns = f"{other}-legacy-alb-{int(seed[30:38], 16) % 10**9}.{region}.elb.amazonaws.com"
    lbs = [InventoryItem(
        id=f"arn:aws:elasticloadbalancing:{region}:{account}:loadbalancer/app/{other}-legacy-alb/{seed[14:30]}",
        kind="elasticloadbalancing:loadbalancer", category=LOAD_BALANCERS, name=f"{other}-legacy-alb",
        region=region, status="active", created_at=OLDER,
        console_url=console(f"ec2/home?region={region}#LoadBalancers:search={other}-legacy-alb"),
        counts={"listeners": 1, "target_groups": 1, "targets": 2, "healthy_targets": 0},
        attributes={"lb_type": "application", "scheme": "internet-facing", "dns_name": legacy_alb_dns, "ip_address_type": "ipv4",
                    "zones": f"{zone_a}, {zone_b}"},
        relations={d.REL_NETWORK: (prod_vpc,), d.REL_SUBNET: (prod_pub_a, prod_pub_b), d.REL_FIREWALL: (alb_sg,)},
        details={"listeners": [{"protocol": "HTTP", "port": 80, "action": "forward", "certificate": "no"}],
                 "target_groups": [{"name": f"{other}-legacy-tg", "protocol": "HTTP", "port": 8080, "target_type": "ip", "targets": 2, "healthy": 0}]},
        tags={"Name": f"{other}-legacy-alb"}, flags=(d.FLAG_INTERNET_FACING, d.FLAG_NO_HEALTHY_TARGETS),
        est_monthly_usd=aws.ALB_MONTHLY, cost_note="hourly charge; capacity units extra",
    )]
    if active and env.alb_dns and ".elb." in env.alb_dns:
        lb_name = env.alb_dns.split(".")[0].rsplit("-", 1)[0]
        lbs.append(InventoryItem(
            id=f"arn:aws:elasticloadbalancing:{region}:{account}:loadbalancer/app/{lb_name}/{seed[38:54]}",
            kind="elasticloadbalancing:loadbalancer", category=LOAD_BALANCERS, name=lb_name, region=region,
            status="active", created_at=created, launchpad_managed=True, launchpad_infra_id=infra_id,
            console_url=console(f"ec2/home?region={region}#LoadBalancers:search={lb_name}"),
            counts={"listeners": 2, "target_groups": 1, "targets": 1, "healthy_targets": 1},
            attributes={"lb_type": "application", "scheme": "internet-facing", "dns_name": env.alb_dns},
            details={"listeners": [{"protocol": "HTTPS", "port": 443, "action": "forward", "certificate": "yes"},
                                   {"protocol": "HTTP", "port": 80, "action": "redirect", "certificate": "no"}]},
            flags=(d.FLAG_INTERNET_FACING,), est_monthly_usd=aws.ALB_MONTHLY, cost_note="hourly charge; capacity units extra",
        ))

    # ── storage, registries, dns, cdn, identity, observability ──────────────────
    storage = [
        InventoryItem(
            id=f"arn:aws:s3:::{team}-assets-{suffix}", kind="s3:bucket", category=STORAGE, name=f"{team}-assets-{suffix}", region=region,
            status="private", created_at=OLD, console_url=f"https://s3.console.aws.amazon.com/s3/buckets/{team}-assets-{suffix}",
            attributes={"public_access_block": "all four on", "bucket_policy": "not public", "versioning": "Enabled", "encryption": "AES256"},
            tags=tagged(f"{team}-assets"), cost_note="0.023/GB-month of objects; metadata only, no object was listed or read",
        ),
        InventoryItem(
            id=f"arn:aws:s3:::{team}-logs-{suffix}", kind="s3:bucket", category=STORAGE, name=f"{team}-logs-{suffix}", region=region,
            status="private", created_at=OLD, console_url=f"https://s3.console.aws.amazon.com/s3/buckets/{team}-logs-{suffix}",
            attributes={"public_access_block": "all four on", "bucket_policy": "not public", "versioning": "Disabled", "encryption": "AES256"},
            flags=(d.FLAG_NO_VERSIONING, d.FLAG_UNTAGGED), cost_note="0.023/GB-month of objects; metadata only, no object was listed or read",
        ),
        InventoryItem(
            id=f"arn:aws:s3:::legacy-site-{suffix}", kind="s3:bucket", category=STORAGE, name=f"legacy-site-{suffix}", region="us-east-1",
            status="public", created_at=OLDER, console_url=f"https://s3.console.aws.amazon.com/s3/buckets/legacy-site-{suffix}",
            attributes={"public_access_block": "incomplete", "bucket_policy": "public", "versioning": "Disabled", "encryption": "none"},
            flags=(d.FLAG_PUBLIC_BUCKET, d.FLAG_UNENCRYPTED, d.FLAG_NO_VERSIONING, d.FLAG_UNTAGGED),
            cost_note="0.023/GB-month of objects; metadata only, no object was listed or read",
        ),
        InventoryItem(
            id=stopped_vol, kind="ec2:volume", category=STORAGE, name=stopped_vol, region=region, status="in-use", created_at=OLDER,
            console_url=ec2_console(f"VolumeDetails:volumeId={stopped_vol}"), counts={"gib": 100, "iops": 3000},
            attributes={"volume_type": "gp3", "zone": zone_a, "encrypted": "yes", "attached_to": stopped, "device": "/dev/xvda"},
            relations={d.REL_PARENT: (stopped,)}, flags=(d.FLAG_UNTAGGED,), est_monthly_usd=8.0, cost_note="0.08/GB-month, attached or not",
        ),
        InventoryItem(
            id=loose_vol, kind="ec2:volume", category=STORAGE, name="old-data", region=region, status="available", created_at=OLDER,
            console_url=ec2_console(f"VolumeDetails:volumeId={loose_vol}"), counts={"gib": 200, "iops": 600},
            attributes={"volume_type": "gp2", "zone": zone_a, "encrypted": "no"}, tags={"Name": "old-data"},
            flags=(d.FLAG_UNATTACHED_VOLUME, d.FLAG_UNENCRYPTED), est_monthly_usd=20.0, cost_note="0.1/GB-month, attached or not",
        ),
        InventoryItem(
            id=f"snapshots:{region}", kind="ec2:snapshot", category=STORAGE, name="EBS snapshots (14)", region=region, status="completed",
            console_url=ec2_console("Snapshots:visibility=owned-by-me"), counts={"snapshots": 14, "gib": 560, "unencrypted": 3},
            attributes={"summary": "one row for every snapshot this account owns in the region"},
            est_monthly_usd=28.0, cost_note="0.05/GB-month on the source volumes' full size (an upper bound; snapshots are incremental)",
        ),
    ]
    registries = [
        InventoryItem(
            id=f"arn:aws:ecr:{region}:{account}:repository/{team}/api", kind="ecr:repository", category=REGISTRIES, name=f"{team}/api",
            region=region, status="scan on push", created_at=OLD,
            console_url=console(f"ecr/repositories/private/{account}/{team}/api?region={region}"), counts={"images": 37},
            attributes={"uri": f"{account}.dkr.ecr.{region}.amazonaws.com/{team}/api", "tag_mutability": "immutable", "encryption": "aes256"},
            tags=tagged(f"{team}/api"), est_monthly_usd=0.3, cost_note="0.10/GB-month of images",
        ),
        InventoryItem(
            id=f"arn:aws:ecr:{region}:{account}:repository/{other}/web", kind="ecr:repository", category=REGISTRIES, name=f"{other}/web",
            region=region, status="no scan on push", created_at=OLDER,
            console_url=console(f"ecr/repositories/private/{account}/{other}/web?region={region}"), counts={"images": 12},
            attributes={"uri": f"{account}.dkr.ecr.{region}.amazonaws.com/{other}/web", "tag_mutability": "mutable", "encryption": "aes256"},
            flags=(d.FLAG_UNTAGGED,), est_monthly_usd=0.3, cost_note="0.10/GB-month of images",
        ),
    ]
    zone_id = f"Z{seed[40:53].upper()}"
    dns = [
        InventoryItem(
            id=zone_id, kind="route53:hostedzone", category=DNS, name=f"{team}.example.com", region=GLOBAL, status="public",
            console_url=f"https://us-east-1.console.aws.amazon.com/route53/v2/hostedzones#ListRecordSets/{zone_id}",
            counts={"records": 24}, est_monthly_usd=0.5, cost_note="0.50/month (Launchpad never creates zones; it writes records in yours)",
        ),
        InventoryItem(
            id=f"Z{seed[53:66].upper()}", kind="route53:hostedzone", category=DNS, name=f"{team}.internal", region=GLOBAL, status="private",
            console_url=f"https://us-east-1.console.aws.amazon.com/route53/v2/hostedzones#ListRecordSets/Z{seed[53:66].upper()}",
            counts={"records": 6}, attributes={"comment": f"private zone for {prod_vpc}"},
            est_monthly_usd=0.5, cost_note="0.50/month (Launchpad never creates zones; it writes records in yours)",
        ),
    ]
    dist_id = f"E{seed[6:19].upper()}"
    cdn = [InventoryItem(
        id=f"arn:aws:cloudfront::{account}:distribution/{dist_id}", kind="cloudfront:distribution", category=CDN,
        name=f"www.{team}.example.com", region=GLOBAL, status="deployed", created_at=OLD,
        console_url=f"https://us-east-1.console.aws.amazon.com/cloudfront/v4/home#/distributions/{dist_id}",
        counts={"origins": 1, "aliases": 2},
        attributes={"domain": f"d{seed[19:32]}.cloudfront.net", "aliases": f"www.{team}.example.com, {team}.example.com",
                    "origins": legacy_alb_dns, "price_class": "PriceClass_100", "http_version": "http2and3"},
        details={"origins": [{"domain": legacy_alb_dns, "id": "alb"}]}, flags=(d.FLAG_INTERNET_FACING,),
        est_monthly_usd=0.0, cost_note="no fixed fee; requests and data transfer while it serves traffic",
    )]
    identity = [
        InventoryItem(
            id="iam:account-summary", kind="iam:account", category=IDENTITY, name="IAM in this account", region=GLOBAL, status="mfa on root",
            console_url="https://us-east-1.console.aws.amazon.com/iam/home#/home",
            counts={"roles": 42 + pick % 20, "users": 3, "groups": 2, "policies": 18, "access_keys_per_user_quota": 2},
            attributes={"summary": "counts only; no user, key or policy document was read"}, est_monthly_usd=0.0, cost_note="free",
        ),
        InventoryItem(
            id=f"arn:aws:iam::{account}:role/{aws.ROLE_NAME}", kind="iam:role", category=IDENTITY, name=aws.ROLE_NAME, region=GLOBAL,
            status="used", created_at=created, launchpad_managed=True,
            console_url=f"https://us-east-1.console.aws.amazon.com/iam/home#/roles/details/{aws.ROLE_NAME}",
            counts={"attached_policies": 1, "inline_policies": 0},
            attributes={"last_used_region": region, "max_session": "60 min", "policies": "LaunchpadDeploymentPolicy", "trust": "web identity"},
            est_monthly_usd=0.0, cost_note="free",
        ),
    ]
    observability = [
        InventoryItem(
            id=f"arn:aws:cloudwatch:{region}:{account}:alarm:{team}-alb-5xx", kind="cloudwatch:alarm", category=OBSERVABILITY,
            name=f"{team}-alb-5xx", region=region, status="ok", created_at=OLD,
            console_url=console(f"cloudwatch/home?region={region}#alarmsV2:alarm/{team}-alb-5xx"), counts={"actions": 1},
            attributes={"metric": "AWS/ApplicationELB HTTPCode_ELB_5XX_Count", "threshold": "Sum GreaterThanThreshold 50.0", "actions_enabled": "yes"},
            est_monthly_usd=0.1, cost_note="0.10/month per standard-resolution alarm",
        ),
        InventoryItem(
            id=f"arn:aws:cloudwatch:{region}:{account}:alarm:{team}-orders-cpu", kind="cloudwatch:alarm", category=OBSERVABILITY,
            name=f"{team}-orders-cpu", region=region, status="alarm", created_at=OLD,
            console_url=console(f"cloudwatch/home?region={region}#alarmsV2:alarm/{team}-orders-cpu"), counts={"actions": 1},
            attributes={"metric": "AWS/RDS CPUUtilization", "threshold": "Average GreaterThanThreshold 80.0", "actions_enabled": "yes",
                        "state_reason": "Threshold Crossed: 3 datapoints were greater than the threshold (80.0)."},
            est_monthly_usd=0.1, cost_note="0.10/month per standard-resolution alarm",
        ),
        InventoryItem(
            id=f"arn:aws:cloudwatch:{region}:{account}:alarm:legacy-disk", kind="cloudwatch:alarm", category=OBSERVABILITY,
            name="legacy-disk", region=region, status="insufficient_data", created_at=OLDER,
            console_url=console(f"cloudwatch/home?region={region}#alarmsV2:alarm/legacy-disk"), counts={"actions": 0},
            attributes={"metric": "CWAgent disk_used_percent", "threshold": "Average GreaterThanThreshold 90.0", "actions_enabled": "no"},
            est_monthly_usd=0.1, cost_note="0.10/month per standard-resolution alarm",
        ),
        InventoryItem(
            id=f"arn:aws:logs:{region}:{account}:log-group:/aws/eks/{team}-prod/cluster", kind="logs:log-group", category=OBSERVABILITY,
            name=f"/aws/eks/{team}-prod/cluster", region=region, status="30 day retention", created_at=OLD,
            console_url=console(f"cloudwatch/home?region={region}#logsV2:log-groups/log-group/%2Faws%2Feks%2F{team}-prod%2Fcluster"),
            counts={"stored_mib": 812, "retention_days": 30}, attributes={"log_class": "STANDARD", "encrypted": "default"},
            est_monthly_usd=0.024, cost_note="0.03/GB-month stored; ingestion extra",
        ),
        InventoryItem(
            id=f"arn:aws:logs:{region}:{account}:log-group:/ecs/{other}-legacy", kind="logs:log-group", category=OBSERVABILITY,
            name=f"/ecs/{other}-legacy", region=region, status="never expires", created_at=OLDER,
            console_url=console(f"cloudwatch/home?region={region}#logsV2:log-groups/log-group/%2Fecs%2F{other}-legacy"),
            counts={"stored_mib": 2355, "retention_days": 0}, attributes={"log_class": "STANDARD", "encrypted": "default"},
            flags=(d.FLAG_NO_RETENTION,), est_monthly_usd=0.069, cost_note="0.03/GB-month stored; ingestion extra",
        ),
    ]

    # Launchpad's own network when the environment is up: tagged, linked, managed.
    if active:
        managed_vpc = hexid("vpc", "launchpad")
        managed_pub, managed_priv = hexid("subnet", "lp-pub"), hexid("subnet", "lp-priv")
        managed_sg = hexid("sg", "lp")
        managed_tags = {"Name": f"infra-{suffix}", "launchpad:infra": infra_id, "launchpad:managed": "true"}
        networks += [
            InventoryItem(
                id=managed_vpc, kind="ec2:vpc", category=NETWORKS, name=f"infra-{suffix}", region=region, status="available",
                created_at=created, launchpad_managed=True, launchpad_infra_id=infra_id,
                console_url=vpc_console(f"VpcDetails:VpcId={managed_vpc}"), counts={"subnets": 2, "public_subnets": 1, "flow_logs": 1},
                attributes={"cidr": "10.42.0.0/16", "default": "no", "tenancy": "default", "flow_logs": "cloud-watch-logs"},
                tags=managed_tags, est_monthly_usd=0.0,
            ),
            InventoryItem(
                id=managed_pub, kind="ec2:subnet", category=NETWORKS, name=f"infra-{suffix}-public-a", region=region, status="available",
                created_at=created, launchpad_managed=True, launchpad_infra_id=infra_id,
                console_url=vpc_console(f"SubnetDetails:subnetId={managed_pub}"), counts={"free_ips": 248},
                attributes={"cidr": "10.42.0.0/24", "zone": zone_a, "exposure": "public", "auto_public_ip": "no"},
                relations={d.REL_NETWORK: (managed_vpc,)}, tags=managed_tags, flags=(d.FLAG_PUBLIC_SUBNET,), est_monthly_usd=0.0,
            ),
            InventoryItem(
                id=managed_priv, kind="ec2:subnet", category=NETWORKS, name=f"infra-{suffix}-private-a", region=region, status="available",
                created_at=created, launchpad_managed=True, launchpad_infra_id=infra_id,
                console_url=vpc_console(f"SubnetDetails:subnetId={managed_priv}"), counts={"free_ips": 244},
                attributes={"cidr": "10.42.10.0/24", "zone": zone_a, "exposure": "private", "auto_public_ip": "no"},
                relations={d.REL_NETWORK: (managed_vpc,)}, tags=managed_tags, est_monthly_usd=0.0,
            ),
            InventoryItem(
                id=managed_sg, kind="ec2:security-group", category=NETWORKS, name=f"infra-{suffix}-app", region=region, status="restricted",
                created_at=created, launchpad_managed=True, launchpad_infra_id=infra_id,
                console_url=ec2_console(f"SecurityGroup:groupId={managed_sg}"), counts={"inbound_rules": 1, "outbound_rules": 1},
                attributes={"description": "Launchpad application tasks"}, relations={d.REL_NETWORK: (managed_vpc,)},
                details={"inbound": [{"protocol": "tcp", "ports": "8080", "source": hexid("sg", "lp-alb")}],
                         "outbound": [{"protocol": "all", "ports": "all", "source": "0.0.0.0/0"}]},
                tags=managed_tags, est_monthly_usd=0.0,
            ),
        ]

    def ok(category):
        regions = scope.regions or (region,)
        if category in (STORAGE, DNS, CDN, IDENTITY):
            rows = [SectionAccess(category=category, status=ACCESS_OK, region=GLOBAL)]
            return tuple(rows + ([SectionAccess(category=category, status=ACCESS_OK, region=r) for r in regions] if category == STORAGE else []))
        return tuple(SectionAccess(category=category, status=ACCESS_OK, region=r) for r in regions)

    rows = {
        NETWORKS: networks, COMPUTE: compute, KUBERNETES: k8s, CONTAINERS: containers, DATABASES: databases,
        LOAD_BALANCERS: lbs, STORAGE: storage, REGISTRIES: registries, DNS: dns, CDN: cdn, IDENTITY: identity,
        OBSERVABILITY: observability,
    }
    sections = [
        Section(category=c, label=aws.SECTION_LABELS[c], items=tuple(rows[c]), access=ok(c))
        for c in scope.categories if c in rows
    ]
    return build_inventory(port.provider_id, account, scope, sections, labels=aws.SECTION_LABELS, simulated=True)
