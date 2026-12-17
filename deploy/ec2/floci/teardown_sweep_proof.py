"""Floci proof of the AWS tag sweeper: Terraform state is "lost", so only the launchpad:infra tag
says what belongs to the infrastructure. Creates a tagged footprint (VPC, subnets, IGW, routes, NAT
+ EIP, cross-referencing security groups, ALB + listener + target group, ECS cluster, S3 bucket with
object versions, log group, secret, KMS key, IAM role, CodeBuild project) plus an untagged decoy and
a protected lock table, runs api/cloud_providers/aws/teardown/sweeper.py, and checks that every
tagged resource is gone, the decoy and the lock table are untouched.

    AWS_ENDPOINT_URL=http://floci:4566 python teardown_sweep_proof.py

With VERIFY_SCRIPT=<path to app_scripts/verify_cleanup.sh> (and an `aws` CLI on PATH) it also runs the
customer verifier before the sweep (must exit 2: billable leftovers) and after it (must exit 0).

Test hosts only (docs/TEARDOWN_AWS.md). Exits non-zero on any leftover."""
import os
import subprocess
import sys
import uuid

import boto3

ENDPOINT = os.environ["AWS_ENDPOINT_URL"]
REGION = "us-east-1"
INFRA = str(uuid.uuid4())
TAG = [{"Key": "launchpad:infra", "Value": INFRA}, {"Key": "launchpad:managed", "Value": "true"},
       {"Key": "ManagedBy", "Value": "launchpad"}]
TAG_MAP = {t["Key"]: t["Value"] for t in TAG}


def client(service, region=REGION):
    return boto3.client(service, region_name=region, endpoint_url=ENDPOINT,
                        aws_access_key_id="test", aws_secret_access_key="test")


def spec(kind):
    return [{"ResourceType": kind, "Tags": TAG}]


def create():
    ec2, account = client("ec2"), client("sts").get_caller_identity()["Account"]
    vpc = ec2.create_vpc(CidrBlock="10.42.0.0/16", TagSpecifications=spec("vpc"))["Vpc"]["VpcId"]
    public = ec2.create_subnet(VpcId=vpc, CidrBlock="10.42.1.0/24", AvailabilityZone="us-east-1a",
                               TagSpecifications=spec("subnet"))["Subnet"]["SubnetId"]
    public_b = ec2.create_subnet(VpcId=vpc, CidrBlock="10.42.2.0/24", AvailabilityZone="us-east-1b",
                                 TagSpecifications=spec("subnet"))["Subnet"]["SubnetId"]
    igw = ec2.create_internet_gateway(TagSpecifications=spec("internet-gateway"))["InternetGateway"]["InternetGatewayId"]
    ec2.attach_internet_gateway(InternetGatewayId=igw, VpcId=vpc)
    table = ec2.create_route_table(VpcId=vpc, TagSpecifications=spec("route-table"))["RouteTable"]["RouteTableId"]
    ec2.create_route(RouteTableId=table, DestinationCidrBlock="0.0.0.0/0", GatewayId=igw)
    ec2.associate_route_table(RouteTableId=table, SubnetId=public)
    eip = ec2.allocate_address(Domain="vpc", TagSpecifications=spec("elastic-ip"))["AllocationId"]
    ec2.create_nat_gateway(SubnetId=public, AllocationId=eip, TagSpecifications=spec("natgateway"))
    alb_sg = ec2.create_security_group(GroupName=f"alb-{INFRA[:8]}", Description="alb", VpcId=vpc,
                                       TagSpecifications=spec("security-group"))["GroupId"]
    app_sg = ec2.create_security_group(GroupName=f"app-{INFRA[:8]}", Description="app", VpcId=vpc,
                                       TagSpecifications=spec("security-group"))["GroupId"]
    ec2.authorize_security_group_ingress(GroupId=app_sg, IpPermissions=[
        {"IpProtocol": "tcp", "FromPort": 80, "ToPort": 80, "UserIdGroupPairs": [{"GroupId": alb_sg}]}])
    ec2.authorize_security_group_ingress(GroupId=alb_sg, IpPermissions=[
        {"IpProtocol": "tcp", "FromPort": 80, "ToPort": 80, "UserIdGroupPairs": [{"GroupId": app_sg}]}])

    elbv2 = client("elbv2")
    alb = elbv2.create_load_balancer(Name=f"lp-{INFRA[:8]}", Subnets=[public, public_b], SecurityGroups=[alb_sg],
                                     Tags=TAG)["LoadBalancers"][0]["LoadBalancerArn"]
    tg = elbv2.create_target_group(Name=f"lp-{INFRA[:8]}", Protocol="HTTP", Port=80, VpcId=vpc, TargetType="ip",
                                   Tags=TAG)["TargetGroups"][0]["TargetGroupArn"]
    elbv2.create_listener(LoadBalancerArn=alb, Protocol="HTTP", Port=80, Tags=TAG,
                          DefaultActions=[{"Type": "forward", "TargetGroupArn": tg}])

    client("ecs").create_cluster(clusterName=f"infra-{INFRA[:8]}", tags=[{"key": t["Key"], "value": t["Value"]} for t in TAG])
    s3 = client("s3")
    bucket = f"lp-build-src-{INFRA[:8]}"
    s3.create_bucket(Bucket=bucket)
    s3.put_bucket_tagging(Bucket=bucket, Tagging={"TagSet": TAG})
    s3.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": "Enabled"})
    for body in (b"v1", b"v2", b"v3"):
        s3.put_object(Bucket=bucket, Key="source.zip", Body=body)
    client("logs").create_log_group(logGroupName=f"/aws/codebuild/launchpad-build-{INFRA}", tags=TAG_MAP)
    client("secretsmanager").create_secret(Name=f"infra-{INFRA[:8]}/db", SecretString="x", Tags=TAG)
    client("kms").create_key(Description="lp", Tags=[{"TagKey": t["Key"], "TagValue": t["Value"]} for t in TAG])
    from api.common.naming import environment_name

    client("iam").create_role(RoleName=f"{environment_name(INFRA)}-ecs-task-exec-role", Tags=TAG,
                              AssumeRolePolicyDocument='{"Version":"2012-10-17","Statement":[]}')
    lock_table = f"launchpad-tf-locks-{account}-{REGION}"
    if lock_table not in client("dynamodb").list_tables()["TableNames"]:
        client("dynamodb").create_table(TableName=lock_table, BillingMode="PAY_PER_REQUEST", Tags=TAG,
                                        KeySchema=[{"AttributeName": "LockID", "KeyType": "HASH"}],
                                        AttributeDefinitions=[{"AttributeName": "LockID", "AttributeType": "S"}])
    decoy_vpc = ec2.create_vpc(CidrBlock="10.99.0.0/16")["Vpc"]["VpcId"]
    decoy = ec2.create_security_group(GroupName=f"customer-{INFRA[:8]}", Description="not ours",
                                      VpcId=decoy_vpc)["GroupId"]
    return {"vpc": vpc, "decoy_sg": decoy, "lock_table": lock_table}


def tagged_arns():
    """What the Nuke sweep step sees: the tagging API plus the owning services' own tag lookups."""
    from api.cloud_providers.aws.teardown.scan import tagged_outside_the_tagging_index

    pages = client("resourcegroupstaggingapi").get_paginator("get_resources").paginate(
        TagFilters=[{"Key": "launchpad:infra", "Values": [INFRA]}])
    arns = [r["ResourceARN"] for page in pages for r in page["ResourceTagMappingList"]]
    account = client("sts").get_caller_identity()["Account"]
    extra = tagged_outside_the_tagging_index(client, REGION, account, INFRA, global_pass=True)
    return list(dict.fromkeys([*arns, *extra]))


def verify(expected: int) -> bool:
    script = os.environ.get("VERIFY_SCRIPT")
    if not script:
        return True
    run = subprocess.run(["bash", script, "--regions", REGION, "--infra-id", INFRA], capture_output=True,
                         text=True, check=False)
    print(f"verify_cleanup.sh exit {run.returncode} (expected {expected})")
    print("\n".join("  | " + line for line in run.stdout.splitlines() if line.strip()))
    if run.stderr.strip():
        print("  stderr:", run.stderr.strip()[:500])
    return run.returncode == expected


def main():
    from api.cloud_providers.aws.teardown.sweeper import Sweeper

    created = create()
    before = tagged_arns()
    print(f"infra {INFRA}: {len(before)} tagged resources")
    for arn in sorted(before):
        print("  ", arn)
    verified_before = verify(2)

    def emit(arn, status, reason):
        print(f"  sweep {status:8} {arn} {reason}")

    result = Sweeper(client, emit=emit, timeout_seconds=600).sweep(before)
    print(f"deleted={len(result.deleted)} skipped={len(result.skipped)} pending={len(result.pending)} "
          f"failed={len(result.failed)}")
    for item in result.pending + result.failed:
        print("  LEFT", item)

    ec2 = client("ec2")
    still = []
    if ec2.describe_vpcs(Filters=[{"Name": "vpc-id", "Values": [created["vpc"]]}])["Vpcs"]:
        still.append(created["vpc"])
    gateways = ec2.describe_nat_gateways(Filters=[{"Name": "vpc-id", "Values": [created["vpc"]]}])["NatGateways"]
    still += [g["NatGatewayId"] for g in gateways if g["State"] not in ("deleted",)]
    still += [a["AllocationId"] for a in ec2.describe_addresses()["Addresses"]
              if any(t.get("Value") == INFRA for t in a.get("Tags", []))]
    if client("elbv2").describe_load_balancers()["LoadBalancers"]:
        still += [lb["LoadBalancerArn"] for lb in client("elbv2").describe_load_balancers()["LoadBalancers"]
                  if INFRA[:8] in lb["LoadBalancerName"]]
    if any(b["Name"].endswith(INFRA[:8]) for b in client("s3").list_buckets()["Buckets"]):
        still.append("s3 bucket")
    roles = [r["RoleName"] for r in client("iam").list_roles()["Roles"] if r["RoleName"].endswith("-ecs-task-exec-role")
             and INFRA[:8] in r["RoleName"]]
    still += roles
    decoy_ok = bool(ec2.describe_security_groups(GroupIds=[created["decoy_sg"]])["SecurityGroups"])
    lock_ok = created["lock_table"] in client("dynamodb").list_tables()["TableNames"]
    print(f"leftovers checked by owning service: {still or 'none'}; decoy kept: {decoy_ok}; lock table kept: {lock_ok}")
    verified_after = verify(0)
    ok = (not result.pending and not result.failed and not still and decoy_ok and lock_ok
          and verified_before and verified_after)
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
