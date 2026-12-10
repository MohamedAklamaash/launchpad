"""The app security group is created outside terraform state (shared.aws.app_security_group),
so pre-destroy must remove it or the VPC delete fails with DependencyViolation. Found by
the Floci run in docs/LOCAL_AWS_EMULATOR.md: destroy hung until the group was deleted."""
import uuid
from unittest.mock import MagicMock, patch

import pytest
from api.services.terraform_worker import TerraformWorker
from shared.aws.app_security_group import app_security_group_name
from shared.enums.orchestrator import ComputeType

CREDS = {"aws_access_key_id": "AKIA", "aws_secret_access_key": "s", "aws_session_token": "t", "account_id": "123456789012"}
VPC = "vpc-0123456789abcdef0"
APP_SG = "sg-0app"
DB_SG = "sg-0db"


@pytest.fixture
def make_infra(db):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    def _make(vpc_id=VPC):
        user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u", role="super_admin")
        infra = Infrastructure.objects.create(
            user=user, name=f"i-{uuid.uuid4()}", cloud_provider="aws", max_cpu=1.0, max_memory=2.0,
            code="123456789012", compute_type=ComputeType.ECS_FARGATE, metadata={"aws_region": "us-east-1"},
        )
        Environment.objects.create(infrastructure=infra, status="ACTIVE", vpc_id=vpc_id)
        return infra

    return _make


def _ec2(app_sg_found=True):
    ec2 = MagicMock()

    def describe_security_groups(Filters):
        names = {f["Name"]: f["Values"] for f in Filters}
        if "tag:InfraID" in names:
            return {"SecurityGroups": [{"GroupId": DB_SG}]}
        if "group-name" in names:
            return {"SecurityGroups": [{"GroupId": APP_SG}] if app_sg_found else []}
        if names.get("ip-permission.group-id") == [APP_SG]:
            return {"SecurityGroups": [{"GroupId": DB_SG, "IpPermissions": [
                {"IpProtocol": "tcp", "FromPort": 5432, "ToPort": 5432, "UserIdGroupPairs": [{"GroupId": APP_SG}]},
            ]}]}
        return {"SecurityGroups": []}

    ec2.describe_security_groups.side_effect = describe_security_groups
    ec2.describe_network_interfaces.return_value = {"NetworkInterfaces": []}
    return ec2


def _run(infra, ec2):
    with patch("boto3.client", side_effect=lambda svc, **kw: ec2 if svc == "ec2" else MagicMock()):
        TerraformWorker._pre_destroy_cleanup(CREDS, "us-east-1", infra)


@pytest.mark.django_db
def test_app_security_group_is_unreferenced_then_deleted(make_infra):
    """DB_SG is terraform-tagged as ours, as on AWS; a nuke destroys it after this step,
    so its rule naming the app SG must still be revoked first."""
    infra = make_infra()
    ec2 = _ec2()
    _run(infra, ec2)

    lookup = next(c.kwargs["Filters"] for c in ec2.describe_security_groups.call_args_list
                  if any(f["Name"] == "group-name" for f in c.kwargs["Filters"]))
    assert {"Name": "vpc-id", "Values": [VPC]} in lookup
    assert {"Name": "group-name", "Values": [app_security_group_name(str(infra.id))]} in lookup
    ec2.revoke_security_group_ingress.assert_called_once()
    assert ec2.revoke_security_group_ingress.call_args.kwargs["GroupId"] == DB_SG
    ec2.delete_security_group.assert_called_once_with(GroupId=APP_SG)
    assert ec2.method_calls.index(
        next(c for c in ec2.method_calls if c[0] == "revoke_security_group_ingress")
    ) < ec2.method_calls.index(next(c for c in ec2.method_calls if c[0] == "delete_security_group"))


@pytest.mark.django_db
def test_no_vpc_id_never_deletes_by_name_alone(make_infra):
    infra = make_infra(vpc_id=None)
    ec2 = _ec2()
    _run(infra, ec2)
    ec2.delete_security_group.assert_not_called()


@pytest.mark.django_db
def test_missing_app_security_group_is_a_noop(make_infra):
    infra = make_infra()
    ec2 = _ec2(app_sg_found=False)
    _run(infra, ec2)
    ec2.delete_security_group.assert_not_called()


@pytest.mark.django_db
def test_delete_failure_is_non_fatal(make_infra):
    infra = make_infra()
    ec2 = _ec2()
    ec2.delete_security_group.side_effect = Exception("DependencyViolation")
    _run(infra, ec2)
    ec2.delete_security_group.assert_called_once_with(GroupId=APP_SG)
