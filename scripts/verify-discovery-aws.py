#!/usr/bin/env python3
"""Prove the AWS DiscoveryPort against a real account, read-only.

Runs the adapter with a local boto3 session (an AWS CLI profile), then diffs what it found per
category against the raw `aws ... describe-*/list-*` CLI output, printing PASS/FAIL per check.
Only describe/list/get calls are made, by the adapter and by this script; nothing is created,
modified or deleted. The report prints counts and resource ids, never credentials.

    AWS_PROFILE=<profile> python scripts/verify-discovery-aws.py --regions us-east-2,us-east-1

A region an SCP denies must come back as `denied` sections (data), never as a crash: that is a
check too (`--expect-denied us-east-1`).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "deployment-services" / "infrastructure-service"), str(ROOT / "deployment-services")]

from api.cloud_providers import discovery as d
from api.cloud_providers import findings as f
from api.cloud_providers.aws.discovery import AwsDiscoveryPort

READ_ONLY_PREFIXES = ("describe-", "list-", "get-")


def cli(*args, region=None):
    cmd = ["aws", *args, "--output", "json"]
    if region:
        cmd += ["--region", region]
    assert cmd[2].startswith(READ_ONLY_PREFIXES), cmd
    try:
        out = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=120).stdout
    except subprocess.CalledProcessError as e:
        err = (e.stderr or "").strip().splitlines()
        return {"__error__": err[-1] if err else str(e)}
    return json.loads(out) if out.strip() else {}


def ids(section, kind):
    return sorted(i.id for i in section.items if i.kind == kind)


def check(results, name, adapter_ids, raw_ids, *, note=""):
    adapter_ids, raw_ids = sorted(set(adapter_ids)), sorted(set(raw_ids))
    ok = adapter_ids == raw_ids
    results.append((name, ok, len(adapter_ids), len(raw_ids),
                    note or ("" if ok else f"adapter-only={sorted(set(adapter_ids) - set(raw_ids))[:5]} raw-only={sorted(set(raw_ids) - set(adapter_ids))[:5]}")))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--regions", default="us-east-2")
    parser.add_argument("--expect-denied", default="", help="comma list of regions an SCP is expected to deny")
    parser.add_argument("--timeout", type=float, default=90.0)
    parser.add_argument("--json", help="write the inventory (no secrets) to this file")
    args = parser.parse_args()
    regions = tuple(r for r in args.regions.split(",") if r)
    expect_denied = {r for r in args.expect_denied.split(",") if r}

    import boto3

    profile = os.environ.get("AWS_PROFILE")
    session = boto3.Session(profile_name=profile)
    frozen = session.get_credentials()
    if frozen is None:
        print("FAIL: no AWS credentials in the environment or profile; run `aws login`/`aws sso login` first")
        return 2
    frozen = frozen.get_frozen_credentials()
    identity = session.client("sts").get_caller_identity()
    account = identity["Account"]
    print(f"account {account} as {identity['Arn'].split('/')[1] if '/' in identity['Arn'] else identity['Arn']}; regions {', '.join(regions)}")
    creds = {"AWS_ACCESS_KEY_ID": frozen.access_key, "AWS_SECRET_ACCESS_KEY": frozen.secret_key, "AWS_SESSION_TOKEN": frozen.token}

    if os.environ.get("VERIFY_DEBUG"):
        import logging

        logging.basicConfig(level=logging.DEBUG, format="%(message)s")
        logging.getLogger("botocore").setLevel(logging.WARNING)
        logging.getLogger("urllib3").setLevel(logging.WARNING)
    port = AwsDiscoveryPort()
    infra = types.SimpleNamespace(id="verify-discovery", code=account, region=regions[0])
    scope = d.DiscoveryScope(regions=regions, timeout_seconds=args.timeout, max_items_per_section=1000)
    started = time.monotonic()
    inventory = port.discover(infra, creds, scope)
    elapsed = time.monotonic() - started
    print(f"adapter run: {elapsed:.1f}s, partial={inventory.partial}")
    for section in inventory.sections:
        states = ", ".join(f"{a.region}/{a.service}={a.status}" for a in section.access)
        print(f"  {section.category:15} {len(section.items):4} rows  [{states}]")

    results = []
    for region in regions:
        denied_here = {(a.category, a.service) for s in inventory.sections for a in s.access
                       if a.region == region and a.status == d.ACCESS_DENIED}
        if region in expect_denied:
            every = [a for s in inventory.sections for a in s.access if a.region == region]
            # The SCP denies the regional services; whatever it lets through is still read. The
            # only wrong answers are `error` (a crash) and `timeout`.
            results.append((f"{region}: SCP denial surfaces as denied sections (not errors), the rest still read",
                            bool(denied_here) and all(a.status in (d.ACCESS_DENIED, d.ACCESS_OK) for a in every),
                            len(denied_here), len(every),
                            "ok: " + ", ".join(sorted(f"{a.category}/{a.service}" for a in every if a.status == d.ACCESS_OK))))
            continue
        by_region = {s.category: s for s in inventory.sections}
        def in_region(section, kind, region=region):
            return [i.id for i in section.items if i.kind == kind and i.region == region]

        net = by_region[d.NETWORKS]
        raw = cli("ec2", "describe-vpcs", region=region)
        check(results, f"{region}: VPCs", in_region(net, "ec2:vpc"), [v["VpcId"] for v in raw.get("Vpcs", [])])
        raw = cli("ec2", "describe-subnets", region=region)
        check(results, f"{region}: subnets", in_region(net, "ec2:subnet"), [v["SubnetId"] for v in raw.get("Subnets", [])])
        raw = cli("ec2", "describe-security-groups", region=region)
        check(results, f"{region}: security groups", in_region(net, "ec2:security-group"), [v["GroupId"] for v in raw.get("SecurityGroups", [])])
        raw = cli("ec2", "describe-route-tables", region=region)
        check(results, f"{region}: route tables", in_region(net, "ec2:route-table"), [v["RouteTableId"] for v in raw.get("RouteTables", [])])
        raw = cli("ec2", "describe-nat-gateways", region=region)
        check(results, f"{region}: NAT gateways", in_region(net, "ec2:natgateway"), [v["NatGatewayId"] for v in raw.get("NatGateways", [])])
        raw = cli("ec2", "describe-internet-gateways", region=region)
        check(results, f"{region}: internet gateways", in_region(net, "ec2:internet-gateway"), [v["InternetGatewayId"] for v in raw.get("InternetGateways", [])])
        raw = cli("ec2", "describe-vpc-endpoints", region=region)
        check(results, f"{region}: VPC endpoints", in_region(net, "ec2:vpc-endpoint"), [v["VpcEndpointId"] for v in raw.get("VpcEndpoints", [])])
        raw = cli("ec2", "describe-network-acls", region=region)
        check(results, f"{region}: network ACLs", in_region(net, "ec2:network-acl"), [v["NetworkAclId"] for v in raw.get("NetworkAcls", [])])
        raw = cli("ec2", "describe-addresses", region=region)
        check(results, f"{region}: elastic IPs", in_region(net, "ec2:elastic-ip"), [v.get("AllocationId") or v.get("PublicIp") for v in raw.get("Addresses", [])])

        # public/private classification against the raw route tables
        igw_tables = {t["RouteTableId"] for t in raw_tables.get("RouteTables", [])
                      if any(str(r.get("GatewayId", "")).startswith("igw-") and r.get("DestinationCidrBlock") == "0.0.0.0/0" for r in t.get("Routes", []))} if (raw_tables := cli("ec2", "describe-route-tables", region=region)) else set()
        main_by_vpc = {t["VpcId"]: t["RouteTableId"] for t in raw_tables.get("RouteTables", []) if any(a.get("Main") for a in t.get("Associations", []))}
        assoc = {a["SubnetId"]: t["RouteTableId"] for t in raw_tables.get("RouteTables", []) for a in t.get("Associations", []) if a.get("SubnetId")}
        raw_subnets = cli("ec2", "describe-subnets", region=region).get("Subnets", [])
        raw_public = sorted(s["SubnetId"] for s in raw_subnets if (assoc.get(s["SubnetId"]) or main_by_vpc.get(s["VpcId"])) in igw_tables)
        adapter_public = sorted(i.id for i in net.items if i.kind == "ec2:subnet" and i.region == region and d.FLAG_PUBLIC_SUBNET in i.flags)
        check(results, f"{region}: public subnets (route to an IGW)", adapter_public, raw_public)

        raw_open = sorted(g["GroupId"] for g in cli("ec2", "describe-security-groups", region=region).get("SecurityGroups", [])
                          if any(ip.get("CidrIp") == "0.0.0.0/0" for p in g.get("IpPermissions", []) for ip in p.get("IpRanges", []))
                          or any(ip.get("CidrIpv6") == "::/0" for p in g.get("IpPermissions", []) for ip in p.get("Ipv6Ranges", [])))
        adapter_open = sorted(i.id for i in net.items if i.kind == "ec2:security-group" and i.region == region
                              and (d.FLAG_OPEN_TO_WORLD in i.flags or d.FLAG_OPEN_WEB in i.flags))
        check(results, f"{region}: security groups with a 0.0.0.0/0 or ::/0 inbound rule", adapter_open, raw_open)

        comp = by_region[d.COMPUTE]
        raw = cli("ec2", "describe-instances", region=region)
        check(results, f"{region}: EC2 instances", in_region(comp, "ec2:instance"),
              [i["InstanceId"] for r in raw.get("Reservations", []) for i in r.get("Instances", [])])
        raw = cli("autoscaling", "describe-auto-scaling-groups", region=region)
        check(results, f"{region}: Auto Scaling groups", in_region(comp, "autoscaling:group"),
              [g["AutoScalingGroupARN"] for g in raw.get("AutoScalingGroups", [])],
              note=raw.get("__error__", ""))

        raw = cli("eks", "list-clusters", region=region)
        check(results, f"{region}: EKS clusters", [i.name for i in by_region[d.KUBERNETES].items if i.region == region], raw.get("clusters", []))
        raw = cli("ecs", "list-clusters", region=region)
        check(results, f"{region}: ECS clusters", in_region(by_region[d.CONTAINERS], "ecs:cluster"), raw.get("clusterArns", []))
        raw = cli("rds", "describe-db-instances", region=region)
        check(results, f"{region}: RDS instances", in_region(by_region[d.DATABASES], "rds:db"), [i["DBInstanceArn"] for i in raw.get("DBInstances", [])])
        raw = cli("rds", "describe-db-clusters", region=region)
        check(results, f"{region}: RDS clusters", in_region(by_region[d.DATABASES], "rds:cluster"), [i["DBClusterArn"] for i in raw.get("DBClusters", [])])
        raw = cli("elasticache", "describe-replication-groups", region=region)
        check(results, f"{region}: ElastiCache replication groups", in_region(by_region[d.DATABASES], "elasticache:replicationgroup"),
              [i["ARN"] for i in raw.get("ReplicationGroups", [])])
        raw = cli("elbv2", "describe-load-balancers", region=region)
        check(results, f"{region}: load balancers", in_region(by_region[d.LOAD_BALANCERS], "elasticloadbalancing:loadbalancer"),
              [i["LoadBalancerArn"] for i in raw.get("LoadBalancers", [])])
        raw = cli("ec2", "describe-volumes", region=region)
        check(results, f"{region}: EBS volumes", in_region(by_region[d.STORAGE], "ec2:volume"), [v["VolumeId"] for v in raw.get("Volumes", [])])
        raw = cli("ec2", "describe-snapshots", "--owner-ids", "self", region=region)
        snap_rows = [i for i in by_region[d.STORAGE].items if i.kind == "ec2:snapshot" and i.region == region]
        check(results, f"{region}: EBS snapshot count", [str(snap_rows[0].counts["snapshots"])] if snap_rows else [],
              [str(len(raw.get("Snapshots", [])))] if raw.get("Snapshots") else [])
        raw = cli("ecr", "describe-repositories", region=region)
        check(results, f"{region}: ECR repositories", in_region(by_region[d.REGISTRIES], "ecr:repository"), [r["repositoryArn"] for r in raw.get("repositories", [])])
        raw = cli("cloudwatch", "describe-alarms", region=region)
        check(results, f"{region}: CloudWatch alarms", in_region(by_region[d.OBSERVABILITY], "cloudwatch:alarm"), [a["AlarmArn"] for a in raw.get("MetricAlarms", [])],
              note=raw.get("__error__", ""))
        raw = cli("logs", "describe-log-groups", region=region)
        check(results, f"{region}: log groups", in_region(by_region[d.OBSERVABILITY], "logs:log-group"), [g["arn"] for g in raw.get("logGroups", [])])

    storage = inventory.section(d.STORAGE)
    raw = cli("s3api", "list-buckets")
    check(results, "global: S3 buckets", ids(storage, "s3:bucket"), [f"arn:aws:s3:::{b['Name']}" for b in raw.get("Buckets", [])])
    raw = cli("route53", "list-hosted-zones")
    check(results, "global: Route53 hosted zones", ids(inventory.section(d.DNS), "route53:hostedzone"),
          [z["Id"].rsplit("/", 1)[-1] for z in raw.get("HostedZones", [])])
    raw = cli("cloudfront", "list-distributions")
    check(results, "global: CloudFront distributions", ids(inventory.section(d.CDN), "cloudfront:distribution"),
          [x["ARN"] for x in (raw.get("DistributionList") or {}).get("Items", [])])
    raw = cli("iam", "get-role", "--role-name", "LaunchpadDeploymentRole")
    check(results, "global: LaunchpadDeploymentRole", ids(inventory.section(d.IDENTITY), "iam:role"),
          [raw["Role"]["Arn"]] if raw.get("Role") else [], note=raw.get("__error__", ""))

    secretish = [k for s in inventory.sections for i in s.items for k in (*i.attributes, *i.details, *i.tags)
                 if d._SECRET_KEY.search(k) and k not in i.tags]
    results.append(("no secret-looking attribute or detail key anywhere", not secretish, len(secretish), 0, ", ".join(secretish[:5])))
    round_trip = d.Inventory.from_dict(inventory.to_dict()) == inventory
    results.append(("inventory round-trips through its dict (the snapshot cache)", round_trip, 0, 0, ""))
    found = f.build_findings(inventory)
    print(f"\nfindings: {json.dumps(f.findings_summary(found))}")
    for finding in found[:25]:
        print(f"  [{finding.severity:6}] {finding.group:8} {finding.title}  ({finding.region}; {finding.evidence or ''})")

    print("\nchecks:")
    failed = 0
    for name, ok, adapter_count, raw_count, note in results:
        failed += 0 if ok else 1
        print(f"  {'PASS' if ok else 'FAIL'}  {name}: adapter={adapter_count} raw={raw_count}{('  ' + note) if note else ''}")
    print(f"\n{len(results) - failed} passed, {failed} failed")
    if args.json:
        Path(args.json).write_text(json.dumps(inventory.to_dict(), indent=1, default=str))
        print(f"inventory written to {args.json}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
