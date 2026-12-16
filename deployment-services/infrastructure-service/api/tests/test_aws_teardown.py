"""AWS TeardownPort: the resource catalog, the tag sweeper (order, drain waits, skips), the read-only
scan behind inventory()/verify() (scheduled deletions and kept snapshots are 'retained'), the
opt-in to keep snapshots, and the adapter wiring."""
import re
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

ACCOUNT = "123456789012"
NAT = f"arn:aws:ec2:us-east-1:{ACCOUNT}:natgateway/nat-1"
EIP = f"arn:aws:ec2:us-east-1:{ACCOUNT}:elastic-ip/eipalloc-1"
VPC = f"arn:aws:ec2:us-east-1:{ACCOUNT}:vpc/vpc-1"
SVC = f"arn:aws:ecs:us-east-1:{ACCOUNT}:service/env-cluster/web"
SNAP = f"arn:aws:rds:us-east-1:{ACCOUNT}:snapshot:lp-final-1"
KMS = f"arn:aws:kms:us-east-1:{ACCOUNT}:key/k-1"


def _err(code):
    return ClientError({"Error": {"Code": code, "Message": code}}, "Op")


# ── catalog ──

def test_catalog_kinds_are_unique_and_every_template_token_is_known():
    from api.cloud_providers.aws.teardown import catalog

    kinds = [k.kind for k in catalog.kinds()]
    assert len(kinds) == len(set(kinds))
    for kind in catalog.kinds():
        assert set(re.findall(r"\{(\w+)\}", kind.manual)) <= {"region", "arn", "r1", "r2", "r3"}, kind.kind
        assert kind.billable or not kind.usd_per_day, kind.kind


@pytest.mark.parametrize("arn,kind,command", [
    (SVC, "ecs:service", "aws ecs delete-service --region us-east-1 --cluster env-cluster --service web --force"),
    (SNAP, "rds:snapshot", "aws rds delete-db-snapshot --region us-east-1 --db-snapshot-identifier lp-final-1"),
    (f"arn:aws:rds:us-east-1:{ACCOUNT}:cluster-pg:p1", "rds:cluster-pg",
     "aws rds delete-db-cluster-parameter-group --region us-east-1 --db-cluster-parameter-group-name p1"),
    (f"arn:aws:logs:us-east-1:{ACCOUNT}:log-group:/aws/eks/c/cluster:*", "logs:log-group",
     "aws logs delete-log-group --region us-east-1 --log-group-name /aws/eks/c/cluster"),
    (f"arn:aws:eks:us-east-1:{ACCOUNT}:nodegroup/c1/ng1/uuid", "eks:nodegroup",
     "aws eks delete-nodegroup --region us-east-1 --cluster-name c1 --nodegroup-name ng1"),
])
def test_catalog_describes_arns_like_the_customer_script(arn, kind, command):
    from api.cloud_providers.aws.teardown import catalog

    entry = catalog.describe(arn)
    assert entry.kind == kind
    assert catalog.manual_command(entry, arn) == command


def test_unknown_kind_counts_as_billable():
    from api.cloud_providers.aws.teardown import catalog

    entry = catalog.describe(f"arn:aws:mystery:us-east-1:{ACCOUNT}:widget/w")
    assert entry.kind == "unknown" and entry.billable


def test_verify_script_carries_the_current_catalog():
    from api.cloud_providers.aws.teardown import generate

    script = (Path(generate.SCRIPT_PATH)).read_text()
    assert generate.render_region(generate.load_catalog()) in script


# ── sweeper ──

class FakeAws:
    """A tiny account: NAT gateway drains for one pass, the VPC waits on the NAT's EIP."""

    def __init__(self):
        self.calls = []
        self.nat_state = "available"
        self.eip_released = False
        self.ec2 = MagicMock()
        self.ec2.describe_nat_gateways.side_effect = lambda NatGatewayIds: {
            "NatGateways": [{"State": self.nat_state}]}
        self.ec2.delete_nat_gateway.side_effect = self._delete_nat
        self.ec2.describe_addresses.return_value = {"Addresses": [{"AllocationId": "eipalloc-1"}]}
        self.ec2.release_address.side_effect = self._release
        self.ec2.delete_vpc.side_effect = self._delete_vpc
        self.ecs = MagicMock()

    def _delete_nat(self, NatGatewayId):
        self.calls.append("delete_nat")
        self.nat_state = "deleting"

    def _release(self, AllocationId):
        if self.nat_state != "deleted":
            raise _err("InvalidIPAddress.InUse")
        self.calls.append("release_eip")
        self.eip_released = True

    def _delete_vpc(self, VpcId):
        if not self.eip_released:
            raise _err("DependencyViolation")
        self.calls.append("delete_vpc")

    def client(self, service, region):
        return {"ec2": self.ec2, "ecs": self.ecs}[service]


def _sweeper(fake, **kwargs):
    from api.cloud_providers.aws.teardown.sweeper import Sweeper

    def sleep(_seconds):
        if fake.nat_state == "deleting":
            fake.nat_state = "deleted"

    return Sweeper(fake.client, sleep=sleep, **kwargs)


def test_sweeper_deletes_in_dependency_order_and_waits_for_drains():
    fake = FakeAws()
    result = _sweeper(fake).sweep([VPC, EIP, NAT, SVC])

    assert set(result.deleted) == {VPC, EIP, NAT, SVC}
    assert result.pending == [] and result.failed == []
    assert fake.calls == ["delete_nat", "release_eip", "delete_vpc"]
    fake.ecs.update_service.assert_called_once_with(cluster="env-cluster", service="web", desiredCount=0)
    fake.ecs.delete_service.assert_called_once_with(cluster="env-cluster", service="web", force=True)


def test_sweeper_reports_pending_after_its_deadline():
    from api.cloud_providers.aws.teardown.sweeper import Sweeper

    fake = FakeAws()
    clock = iter(range(0, 10_000, 600))
    result = Sweeper(fake.client, sleep=lambda s: None, monotonic=lambda: next(clock), timeout_seconds=900).sweep([NAT])
    assert result.deleted == []
    assert [p["arn"] for p in result.pending] == [NAT]


def test_sweeper_treats_already_gone_as_deleted_and_never_touches_shared_state_or_access():
    from api.cloud_providers.aws.teardown.sweeper import Sweeper

    ecs = MagicMock()
    ecs.update_service.side_effect = _err("ServiceNotFoundException")
    client_for = MagicMock(return_value=ecs)
    protected = [
        f"arn:aws:s3:::launchpad-tf-state-{ACCOUNT}-us-east-1",
        f"arn:aws:dynamodb:us-east-1:{ACCOUNT}:table/launchpad-tf-locks-{ACCOUNT}-us-east-1",
        f"arn:aws:iam::{ACCOUNT}:role/LaunchpadDeploymentRole",
        f"arn:aws:iam::{ACCOUNT}:oidc-provider/launchpad.example",
    ]
    result = Sweeper(client_for, sleep=lambda s: None).sweep([SVC, *protected])
    assert result.deleted == [SVC]
    assert {s["arn"] for s in result.skipped} == set(protected)


def test_sweeper_keeps_snapshots_only_when_asked_and_flags_unknown_kinds():
    from api.cloud_providers.aws.teardown.sweeper import Sweeper

    rds = MagicMock()
    unknown = f"arn:aws:mystery:us-east-1:{ACCOUNT}:widget/w"
    kept = Sweeper(MagicMock(return_value=rds), sleep=lambda s: None, retain_snapshots=True).sweep([SNAP, unknown])
    assert [s["arn"] for s in kept.skipped] == [SNAP]
    assert [f["arn"] for f in kept.failed] == [unknown]
    rds.delete_db_snapshot.assert_not_called()

    gone = Sweeper(MagicMock(return_value=rds), sleep=lambda s: None).sweep([SNAP])
    assert gone.deleted == [SNAP]
    rds.delete_db_snapshot.assert_called_once_with(DBSnapshotIdentifier="lp-final-1")


def test_sweeper_disables_a_cloudfront_distribution_before_deleting_it():
    from api.cloud_providers.aws.teardown.sweeper import Sweeper

    cloudfront = MagicMock()
    config = {"Enabled": True}
    cloudfront.get_distribution_config.side_effect = lambda Id: {"DistributionConfig": dict(config), "ETag": "E1"}
    cloudfront.update_distribution.side_effect = lambda **kw: config.update(Enabled=False)
    cloudfront.get_distribution.return_value = {"Distribution": {"Status": "Deployed"}}
    arn = f"arn:aws:cloudfront::{ACCOUNT}:distribution/D1"
    result = Sweeper(MagicMock(return_value=cloudfront), sleep=lambda s: None).sweep([arn])
    assert result.deleted == [arn]
    cloudfront.delete_distribution.assert_called_once_with(Id="D1", IfMatch="E1")


def test_sweeper_access_denied_is_a_policy_refresh():
    from api.cloud_providers.aws.teardown.sweeper import Sweeper
    from api.services.nuke_errors import PolicyRefreshRequiredForNuke

    ec2 = MagicMock()
    ec2.describe_nat_gateways.side_effect = _err("UnauthorizedOperation")
    with pytest.raises(PolicyRefreshRequiredForNuke):
        Sweeper(MagicMock(return_value=ec2), sleep=lambda s: None).sweep([NAT])


# ── scan / verify ──

@pytest.fixture
def nuke_ctx(db):
    from api.cloud_providers.aws.teardown.nuke import _NukeContext
    from api.cloud_providers.teardown import TeardownOptions
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.nuke_run import NukeRun, initial_steps
    from api.models.user import User

    def _make(retain_snapshots=False):
        owner = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@example.com", user_name="t",
                                    role="super_admin")
        infra = Infrastructure.objects.create(
            user=owner, name=f"i-{uuid.uuid4()}", cloud_provider="aws", max_cpu=1024, max_memory=512, code=ACCOUNT,
            metadata={"aws_region": "us-east-1"}, is_cloud_authenticated=True,
        )
        Environment.objects.create(infrastructure=infra, status="ACTIVE", vpc_id="vpc-1")
        run = NukeRun.objects.create(infrastructure_id=infra.id, infrastructure_name=infra.name, user_id=owner.id,
                                     confirm_name=infra.name, status="RUNNING", steps=initial_steps())
        return _NukeContext(infra=infra, run=run, options=TeardownOptions(retain_snapshots=retain_snapshots))
    return _make


def _clients(tagged):
    tagging = MagicMock()
    tagging.get_paginator.return_value.paginate.return_value = [
        {"ResourceTagMappingList": [{"ResourceARN": a} for a in tagged]}]
    codebuild = MagicMock()
    codebuild.batch_get_projects.return_value = {"projects": []}
    iam = MagicMock()
    iam.get_role.side_effect = _err("NoSuchEntity")
    logs = MagicMock()
    logs.describe_log_groups.return_value = {"logGroups": []}
    s3 = MagicMock()
    s3.list_object_versions.return_value = {}
    dynamodb = MagicMock()
    dynamodb.get_item.return_value = {}
    kms = MagicMock()
    kms.describe_key.return_value = {"KeyMetadata": {"KeyState": "PendingDeletion"}}
    ec2 = MagicMock()
    ec2.describe_nat_gateways.return_value = {"NatGateways": [{"State": "available"}]}
    return {"resourcegroupstaggingapi": tagging, "codebuild": codebuild, "iam": iam, "logs": logs, "s3": s3,
            "dynamodb": dynamodb, "kms": kms, "ec2": ec2, "rds": MagicMock()}


def test_verify_retains_scheduled_and_kept_resources_and_prices_the_rest(nuke_ctx):
    from api.cloud_providers.aws.teardown.nuke import _NukeContext, _verify_nothing_left

    ctx = nuke_ctx(retain_snapshots=True)
    clients = _clients([NAT, KMS, SNAP])
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: clients[service]):
        detail = _verify_nothing_left(ctx)

    assert [l["id"] for l in ctx.run.leftovers] == [NAT]
    assert ctx.run.leftovers[0]["usd_per_day"] == 1.08
    assert ctx.run.leftovers[0]["manual_commands"] == [
        "aws ec2 delete-nat-gateway --region us-east-1 --nat-gateway-id nat-1"]
    retained = {r["id"]: r for r in detail["retained"]}
    assert retained[KMS]["billable"] is False and retained[KMS]["usd_per_day"] == 0.0
    assert retained[SNAP]["billable"] is True and retained[SNAP]["usd_per_day"] > 0
    assert detail["usd_per_day_left"] == 1.08


def test_verify_cannot_claim_clean_when_a_region_could_not_be_read(nuke_ctx):
    from api.cloud_providers.aws.teardown.nuke import _NukeContext, _verify_nothing_left

    ctx = nuke_ctx()
    clients = _clients([])
    clients["resourcegroupstaggingapi"].get_paginator.return_value.paginate.side_effect = _err("ThrottlingException")
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: clients[service]):
        _verify_nothing_left(ctx)
    assert [l["type"] for l in ctx.run.leftovers] == ["unchecked"]


def test_port_verify_report_is_ok_with_only_retained_leftovers(nuke_ctx):
    from api.cloud_providers.aws.teardown.nuke import _NukeContext
    from api.cloud_providers.aws.teardown.port import AwsTeardown
    from api.cloud_providers.teardown import TeardownContext

    nctx = nuke_ctx()
    clients = _clients([KMS])
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: clients[service]):
        report = AwsTeardown(nctx.infra).verify(TeardownContext(infra=nctx.infra))
    assert report.ok
    assert [r.status for r in report.leftovers] == ["retained"]


def test_inventory_lists_launchpads_access_last(nuke_ctx):
    from api.cloud_providers.aws.teardown.nuke import _NukeContext
    from api.cloud_providers.aws.teardown.port import AwsTeardown
    from api.cloud_providers.teardown import TeardownContext

    nctx = nuke_ctx()
    clients = _clients([NAT])
    clients["iam"].get_role.side_effect = lambda RoleName: (
        {"Role": {}} if RoleName == "LaunchpadDeploymentRole" else (_ for _ in ()).throw(_err("NoSuchEntity")))
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: clients[service]):
        inventory = AwsTeardown(nctx.infra).inventory(TeardownContext(infra=nctx.infra))
    assert [(r.kind, r.owner) for r in inventory] == [("ec2:natgateway", "terraform"), ("iam:role", "access")]


# ── retain snapshots, steps, adapter ──

def test_kept_snapshots_are_not_deleted_and_terraform_keeps_a_final_snapshot(nuke_ctx):
    from api.cloud_providers.aws.teardown.nuke import (
        _cleanup_database_snapshots,
        _run_terraform_teardown,
    )

    ctx = nuke_ctx(retain_snapshots=True)
    with patch("api.cloud_providers.aws.teardown.nuke.boto3.client") as boto_client:
        detail = _cleanup_database_snapshots(ctx)
    boto_client.assert_not_called()
    assert detail["snapshots_deleted"] == []

    with patch("api.cloud_providers.aws.teardown.nuke._delete_app_security_group"), \
         patch("api.cloud_providers.aws.teardown.nuke.TerraformWorker.destroy") as destroy:
        ctx.infra.environments.update(status="DESTROYED")
        _run_terraform_teardown(ctx)
    destroy.assert_called_once_with(str(ctx.infra.id), nuke=True, retain_snapshots=True)


def test_port_steps_are_the_nuke_steps_with_sweep_before_verify(nuke_ctx):
    from api.cloud_providers.aws.teardown.port import AwsTeardown
    from api.cloud_providers.teardown import TeardownContext
    from api.models.nuke_run import NUKE_STEP_DEFINITIONS

    nctx = nuke_ctx()
    keys = [key for key, _label, _fn, _resumable in AwsTeardown(nctx.infra).steps(TeardownContext(infra=nctx.infra))]
    assert keys == [key for key, _label in NUKE_STEP_DEFINITIONS]
    assert keys.index("sweep") < keys.index("verify") < keys.index("deployment_role")


def test_adapter_returns_the_aws_port_for_real_infrastructures(nuke_ctx):
    from api.cloud_providers.aws.teardown.port import AwsTeardown
    from api.cloud_providers.registry import adapter_for
    from api.cloud_providers.teardown import SimulatedTeardown

    infra = nuke_ctx().infra
    with patch("api.cloud_providers.adapters.base.CloudProviderAdapter.teardown_is_simulated", return_value=False):
        assert isinstance(adapter_for("aws").teardown(infra), AwsTeardown)
    infra.is_mock = True
    assert isinstance(adapter_for("aws").teardown(infra), SimulatedTeardown)


def test_access_resources_map_the_role_step():
    from api.cloud_providers.aws.teardown.port import access_resources

    infra = MagicMock(code=ACCOUNT)
    manual = access_resources(infra, {"action": "customer_delete_required", "console_url": "https://console"})
    assert manual[0].status == "manual" and manual[0].link == "https://console" and manual[0].manual_commands
    kept = access_resources(infra, {"action": "kept", "reason": "shared with 1 other infrastructure(s)"})
    assert kept[0].status == "retained"
    deleted = access_resources(infra, {"action": "deleted", "oidc_provider": "deleted"})
    assert [r.status for r in deleted] == ["deleted", "deleted"]
