"""Tests for api.mock.aws_fixtures — synthesized dev-mode AWS outputs/metadata.

Validates the synthesized values satisfy the same shape/validation the real
publish path enforces (alb_dns pattern, hex-only sg-/vpc- ids).
"""
import re
import uuid
from types import SimpleNamespace

import pytest
from api.common import naming
from api.mock import aws_fixtures
from shared.enums.orchestrator import ComputeType

# Same regex the publish path in terraform_worker._save_outputs uses.
SG_RE = re.compile(r"^sg-[0-9a-f]{8,17}$")
ALB_DNS_RE = re.compile(r"^lp-[0-9a-f]{8}-alb-\d{10}\.[a-z0-9-]+\.elb\.amazonaws\.com$")
VPC_RE = re.compile(r"^vpc-[0-9a-f]{8,17}$")


class _FakeInfra:
    def __init__(self, id=None, code="123456789012", metadata=None):
        self.id = id or uuid.uuid4()
        self.code = code
        self.metadata = metadata


def test_resolve_region_from_metadata():
    infra = _FakeInfra(metadata={"aws_region": "eu-west-1"})
    assert aws_fixtures.resolve_region(infra) == "eu-west-1"


def test_resolve_region_defaults_when_missing():
    assert aws_fixtures.resolve_region(_FakeInfra(metadata=None)) == "us-west-2"
    assert aws_fixtures.resolve_region(_FakeInfra(metadata={})) == "us-west-2"


ALL_FIELDS = {
    "vpc_id",
    "cluster_arn",
    "alb_arn",
    "alb_dns",
    "alb_security_group_id",
    "target_group_arn",
    "ecr_repository_url",
    "ecs_task_execution_role_arn",
    "build_project",
    "build_source_bucket",
    "build_log_group",
}
BUILD_FIELDS = {"build_project", "build_source_bucket", "build_log_group"}
EKS_FILLED_FIELDS = {"vpc_id", "cluster_arn", "alb_dns", "ecr_repository_url", *BUILD_FIELDS}


def test_synthesize_ecs_outputs_fills_every_field():
    outputs = aws_fixtures.synthesize_environment_outputs(_FakeInfra(), "us-east-1", ComputeType.ECS_FARGATE)
    assert set(outputs) == ALL_FIELDS
    assert all(outputs[k] for k in ALL_FIELDS)


def test_synthesize_eks_outputs_fills_only_eks_subset():
    outputs = aws_fixtures.synthesize_environment_outputs(_FakeInfra(), "us-east-1", ComputeType.EKS)
    assert set(outputs) == ALL_FIELDS
    assert all(outputs[k] for k in EKS_FILLED_FIELDS)
    assert all(outputs[k] is None for k in ALL_FIELDS - EKS_FILLED_FIELDS)
    assert ":cluster/infra-" in outputs["cluster_arn"]
    assert outputs["cluster_arn"].startswith("arn:aws:eks:")


def test_alb_dns_matches_publish_pattern():
    outputs = aws_fixtures.synthesize_environment_outputs(_FakeInfra(), "us-east-1", ComputeType.ECS_FARGATE)
    assert ALB_DNS_RE.match(outputs["alb_dns"])
    assert outputs["alb_dns"].endswith(".elb.amazonaws.com")


def test_sg_and_vpc_ids_are_hex_only_and_pass_validation():
    outputs = aws_fixtures.synthesize_environment_outputs(_FakeInfra(), "us-east-1", ComputeType.ECS_FARGATE)
    assert SG_RE.match(outputs["alb_security_group_id"]), outputs["alb_security_group_id"]
    assert VPC_RE.match(outputs["vpc_id"]), outputs["vpc_id"]


def test_assumed_role_metadata_is_marked_mock():
    meta = aws_fixtures.synthesize_assumed_role_metadata(_FakeInfra())
    assert meta["is_mock"] is True
    assert meta["aws_access_key_id"].startswith("ASIAMOCK")
    assert "assumed_role_arn" in meta
    assert "expiration" in meta


@pytest.mark.parametrize("engine,pattern", [
    ("postgres", r"lp-orders-[0-9a-f]{8}\.[0-9a-f]{12}\.us-east-1\.rds\.amazonaws\.com"),
    ("mysql", r"lp-orders-[0-9a-f]{8}\.[0-9a-f]{12}\.us-east-1\.rds\.amazonaws\.com"),
    ("redis", r"master\.lp-orders-[0-9a-f]{8}\.[0-9a-f]{6}\.us-east-1\.cache\.amazonaws\.com"),
    ("docdb", r"lp-orders-[0-9a-f]{8}\.cluster-[0-9a-f]{12}\.us-east-1\.docdb\.amazonaws\.com"),
])
def test_demo_database_host_has_the_aws_service_shape(engine, pattern):
    db = SimpleNamespace(id=uuid.uuid4(), name="orders", engine=engine, environment_id=uuid.uuid4(),
                         module_name=lambda: "db_x")
    host = aws_fixtures.synthesize_database_outputs(db, region="us-east-1", account_id="123456789012")["db_x_endpoint"]
    assert re.fullmatch(pattern, host)
    assert "mock" not in host and not host.endswith(".local")


def test_synthesized_build_names_match_the_build_module():
    infra = _FakeInfra()
    outputs = aws_fixtures.synthesize_environment_outputs(infra, "us-east-1", ComputeType.ECS_FARGATE)
    env_name = naming.environment_name(infra.id)
    assert outputs["build_project"] == f"{env_name}-build"
    assert outputs["build_source_bucket"].startswith(f"{env_name}-build-src-")
    assert outputs["build_log_group"] == f"/launchpad/build/{env_name}"


def test_vm_outputs_carry_no_builder():
    outputs = aws_fixtures.synthesize_environment_outputs(_FakeInfra(), "us-east-1", ComputeType.EC2)
    assert not BUILD_FIELDS & set(outputs)
