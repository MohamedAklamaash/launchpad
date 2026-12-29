"""Inventory actions: the role gate, the audit row, the demo effect on the cached rows, and the AWS
port against a stateful fake of the few EC2 calls it makes (managed and group-member refusals,
idempotency by state, typed confirmation, AccessDenied as `grant_missing`)."""
import fnmatch
import json
from pathlib import Path

import pytest
from api.cloud_providers import actions as a
from api.cloud_providers.aws import inventory_actions as aws_actions
from api.cloud_providers.aws.inventory_actions import AwsActionPort
from api.models.cloud_action_event import CloudActionEvent
from api.models.discovery_snapshot import DiscoverySnapshot
from api.tests.org_authz_support import (
    add_member,
    call,
    make_infra,
    make_org,
    token_user,
)
from botocore.exceptions import ClientError

pytestmark = pytest.mark.django_db

CREDS = {"AWS_ACCESS_KEY_ID": "AKIA", "AWS_SECRET_ACCESS_KEY": "s", "AWS_SESSION_TOKEN": "t"}
POLICY = Path(aws_actions.__file__).parent / "iam_policy" / "policy.json"


def _err(code, message="x"):
    return ClientError({"Error": {"Code": code, "Message": message}}, "Op")


class FakeEc2:
    """Just the EC2 calls the port makes, over mutable dicts."""

    def __init__(self):
        self.instances = {}
        self.volumes = {}
        self.groups = {}
        self.addresses = {}
        self.enis = []
        self.tags = {}
        self.calls = []
        self.deny = set()

    def _do(self, op):
        self.calls.append(op)
        if op in self.deny:
            raise _err("UnauthorizedOperation", f"You are not authorized to perform: ec2:{op}")

    def describe_instances(self, InstanceIds):
        self._do("DescribeInstances")
        return {"Reservations": [{"Instances": [self.instances[InstanceIds[0]]]}]}

    def start_instances(self, InstanceIds):
        self._do("StartInstances")
        self.instances[InstanceIds[0]]["State"]["Name"] = "pending"

    def stop_instances(self, InstanceIds):
        self._do("StopInstances")
        self.instances[InstanceIds[0]]["State"]["Name"] = "stopping"

    def reboot_instances(self, InstanceIds):
        self._do("RebootInstances")

    def describe_volumes(self, VolumeIds):
        self._do("DescribeVolumes")
        if VolumeIds[0] not in self.volumes:
            raise _err("InvalidVolume.NotFound")
        return {"Volumes": [self.volumes[VolumeIds[0]]]}

    def delete_volume(self, VolumeId):
        self._do("DeleteVolume")
        del self.volumes[VolumeId]

    def describe_security_groups(self, GroupIds):
        self._do("DescribeSecurityGroups")
        if GroupIds[0] not in self.groups:
            raise _err("InvalidGroup.NotFound")
        return {"SecurityGroups": [self.groups[GroupIds[0]]]}

    def describe_network_interfaces(self, Filters, MaxResults):
        self._do("DescribeNetworkInterfaces")
        return {"NetworkInterfaces": self.enis}

    def delete_security_group(self, GroupId):
        self._do("DeleteSecurityGroup")
        del self.groups[GroupId]

    def describe_addresses(self, AllocationIds):
        self._do("DescribeAddresses")
        if AllocationIds[0] not in self.addresses:
            raise _err("InvalidAllocationID.NotFound")
        return {"Addresses": [self.addresses[AllocationIds[0]]]}

    def release_address(self, AllocationId):
        self._do("ReleaseAddress")
        del self.addresses[AllocationId]

    def get_paginator(self, name):
        assert name == "describe_tags"
        fake = self

        class P:
            def paginate(self, Filters):
                rid = Filters[0]["Values"][0]
                yield {"Tags": [{"Key": k, "Value": v} for k, v in fake.tags.get(rid, {}).items()]}

        return P()

    def create_tags(self, Resources, Tags):
        self._do("CreateTags")
        self.tags.setdefault(Resources[0], {}).update({t["Key"]: t["Value"] for t in Tags})

    def delete_tags(self, Resources, Tags):
        self._do("DeleteTags")
        for t in Tags:
            self.tags.get(Resources[0], {}).pop(t["Key"], None)


@pytest.fixture
def ec2(monkeypatch):
    fake = FakeEc2()
    monkeypatch.setattr(AwsActionPort, "_client", lambda self, credentials, service, region: fake)
    return fake


def _req(action, kind, rid, **kw):
    return a.ActionRequest(action=action, kind=kind, resource_id=rid, region="us-east-2", **kw)


def _instance(state="running", **tags):
    return {"State": {"Name": state}, "Tags": [{"Key": k, "Value": v} for k, v in tags.items()]}


PORT = AwsActionPort()
I = "i-0abc1234def567890"
VOL = "vol-0abc1234def567890"
SG = "sg-0abc1234def567890"
EIP = "eipalloc-0abc1234def56789"


# ── instances ─────────────────────────────────────────────────────────────────────

def test_stop_then_stop_again_is_idempotent(ec2):
    ec2.instances[I] = _instance(Name="web")
    first = PORT.perform(CREDS, _req("stop", "ec2:instance", I))
    again = PORT.perform(CREDS, _req("stop", "ec2:instance", I))
    assert first.outcome == "done" and again.outcome == "already"
    assert ec2.calls.count("StopInstances") == 1


def test_start_running_is_already_and_start_stopped_starts(ec2):
    ec2.instances[I] = _instance("running")
    assert PORT.perform(CREDS, _req("start", "ec2:instance", I)).outcome == "already"
    ec2.instances[I] = _instance("stopped")
    assert PORT.perform(CREDS, _req("start", "ec2:instance", I)).outcome == "done"


def test_reboot_needs_a_running_instance(ec2):
    ec2.instances[I] = _instance("stopped")
    with pytest.raises(a.ActionRefused) as e:
        PORT.perform(CREDS, _req("reboot", "ec2:instance", I))
    assert e.value.code == "wrong_state" and "RebootInstances" not in ec2.calls


@pytest.mark.parametrize("tags", [{"launchpad:infra": "x"}, {"launchpad:managed": "true"}, {"ManagedBy": "launchpad"}, {"launchpad:app": "y"}])
@pytest.mark.parametrize("action", ["start", "stop", "reboot"])
def test_launchpad_managed_instances_are_refused_from_live_tags(ec2, tags, action):
    ec2.instances[I] = _instance("running", **tags)
    with pytest.raises(a.ActionRefused) as e:
        PORT.perform(CREDS, _req(action, "ec2:instance", I))
    assert e.value.code == "managed"
    assert not {"StartInstances", "StopInstances", "RebootInstances"} & set(ec2.calls)


def test_a_group_member_is_not_stopped(ec2):
    ec2.instances[I] = _instance("running", **{"aws:autoscaling:groupName": "workers"})
    with pytest.raises(a.ActionRefused) as e:
        PORT.perform(CREDS, _req("stop", "ec2:instance", I))
    assert e.value.code == "group_member"


def test_access_denied_names_the_action_and_points_at_refresh_policy(ec2):
    ec2.instances[I] = _instance("running")
    ec2.deny = {"StopInstances"}
    with pytest.raises(a.ActionGrantMissing) as e:
        PORT.perform(CREDS, _req("stop", "ec2:instance", I))
    assert "Refresh policy" in str(e.value) and "ec2:StopInstances" in str(e.value)
    assert e.value.needs == ("ec2:StopInstances",)


def test_a_vanished_resource_is_refused_as_not_found(ec2):
    def gone(InstanceIds):
        raise _err("InvalidInstanceID.NotFound")

    ec2.describe_instances = gone
    with pytest.raises(a.ActionRefused) as e:
        PORT.perform(CREDS, _req("stop", "ec2:instance", I))
    assert e.value.code == "not_found"


# ── tags ──────────────────────────────────────────────────────────────────────────

def test_tags_set_and_remove_and_no_change_is_already(ec2):
    ec2.tags[VOL] = {"team": "a", "old": "1"}
    first = PORT.perform(CREDS, _req("tags", "ec2:volume", VOL, tags_set={"team": "b", "env": "dev"}, tags_remove=("old",)))
    assert first.outcome == "done" and ec2.tags[VOL] == {"team": "b", "env": "dev"}
    again = PORT.perform(CREDS, _req("tags", "ec2:volume", VOL, tags_set={"team": "b"}, tags_remove=("old",)))
    assert again.outcome == "already"


@pytest.mark.parametrize("key", ["aws:cloudformation:stack-name", "launchpad:infra", "launchpad-app", "ManagedBy", "managedby"])
def test_reserved_tag_keys_are_invalid_either_way(ec2, key):
    with pytest.raises(a.ActionInvalid):
        PORT.perform(CREDS, _req("tags", "ec2:volume", VOL, tags_set={key: "x"}))
    with pytest.raises(a.ActionInvalid):
        PORT.perform(CREDS, _req("tags", "ec2:volume", VOL, tags_remove=(key,)))


def test_tags_on_a_managed_resource_are_refused(ec2):
    ec2.tags[VOL] = {"launchpad:infra": "abc"}
    with pytest.raises(a.ActionRefused) as e:
        PORT.perform(CREDS, _req("tags", "ec2:volume", VOL, tags_set={"team": "b"}))
    assert e.value.code == "managed" and "CreateTags" not in ec2.calls


@pytest.mark.parametrize("sets,removes", [({}, ()), ({"": "x"}, ()), ({"k" * 129: "v"}, ()), ({"k": "v" * 257}, ()),
                                           ({"k": "v"}, ("k",)), ({f"k{i}": "v" for i in range(21)}, ())])
def test_tag_edits_are_bounded(ec2, sets, removes):
    with pytest.raises(a.ActionInvalid):
        PORT.perform(CREDS, _req("tags", "ec2:volume", VOL, tags_set=sets, tags_remove=removes))


# ── deletes ───────────────────────────────────────────────────────────────────────

def test_volume_delete_needs_the_typed_name_and_an_unattached_volume(ec2):
    ec2.volumes[VOL] = {"State": "available", "Attachments": [], "Tags": [{"Key": "Name", "Value": "scratch"}]}
    with pytest.raises(a.ActionRefused) as e:
        PORT.perform(CREDS, _req("delete", "ec2:volume", VOL, confirm_name="wrong"))
    assert e.value.code == "confirmation_mismatch" and VOL in ec2.volumes
    ec2.volumes[VOL]["State"], ec2.volumes[VOL]["Attachments"] = "in-use", [{"InstanceId": I}]
    with pytest.raises(a.ActionRefused) as e:
        PORT.perform(CREDS, _req("delete", "ec2:volume", VOL, confirm_name="scratch"))
    assert e.value.code == "in_use" and VOL in ec2.volumes
    ec2.volumes[VOL]["State"], ec2.volumes[VOL]["Attachments"] = "available", []
    assert PORT.perform(CREDS, _req("delete", "ec2:volume", VOL, confirm_name="scratch")).outcome == "done"
    assert PORT.perform(CREDS, _req("delete", "ec2:volume", VOL, confirm_name="scratch")).outcome == "already"


def test_managed_volume_is_never_deleted(ec2):
    ec2.volumes[VOL] = {"State": "available", "Attachments": [], "Tags": [{"Key": "launchpad:infra", "Value": "x"}]}
    with pytest.raises(a.ActionRefused) as e:
        PORT.perform(CREDS, _req("delete", "ec2:volume", VOL, confirm_name=VOL))
    assert e.value.code == "managed" and VOL in ec2.volumes


def test_security_group_delete_refuses_default_and_groups_in_use(ec2):
    ec2.groups[SG] = {"GroupName": "default", "Tags": []}
    with pytest.raises(a.ActionRefused):
        PORT.perform(CREDS, _req("delete", "ec2:security-group", SG, confirm_name="default"))
    ec2.groups[SG] = {"GroupName": "web", "Tags": []}
    ec2.enis = [{"NetworkInterfaceId": "eni-1"}]
    with pytest.raises(a.ActionRefused) as e:
        PORT.perform(CREDS, _req("delete", "ec2:security-group", SG, confirm_name="web"))
    assert e.value.code == "in_use" and SG in ec2.groups
    ec2.enis = []
    assert PORT.perform(CREDS, _req("delete", "ec2:security-group", SG, confirm_name="web")).outcome == "done"


def test_security_group_dependency_violation_is_a_plain_refusal(ec2):
    ec2.groups[SG] = {"GroupName": "web", "Tags": []}

    def boom(GroupId):
        raise _err("DependencyViolation")

    ec2.delete_security_group = boom
    with pytest.raises(a.ActionRefused) as e:
        PORT.perform(CREDS, _req("delete", "ec2:security-group", SG, confirm_name="web"))
    assert e.value.code == "in_use"


def test_elastic_ip_release_needs_it_unassociated(ec2):
    ec2.addresses[EIP] = {"PublicIp": "203.0.113.9", "AssociationId": "eipassoc-1", "Tags": []}
    with pytest.raises(a.ActionRefused):
        PORT.perform(CREDS, _req("delete", "ec2:elastic-ip", EIP, confirm_name="203.0.113.9"))
    ec2.addresses[EIP] = {"PublicIp": "203.0.113.9", "Tags": []}
    assert PORT.perform(CREDS, _req("delete", "ec2:elastic-ip", EIP, confirm_name="203.0.113.9")).outcome == "done"


# ── catalog ───────────────────────────────────────────────────────────────────────

def test_every_needed_action_is_already_allowed_by_the_policy():
    """The grants exist under the policy's service wildcards, which is why this feature adds none.
    If a statement is narrowed so one of these is lost, this fails and the policy needs a bump."""
    document = json.loads(POLICY.read_text())
    allowed = []
    for statement in document["statements"]:
        if statement.get("Effect") == "Allow" and statement.get("Resource") == "*" and "Condition" not in statement:
            actions = statement["Action"]
            allowed += [actions] if isinstance(actions, str) else actions
    missing = [n for n in AwsActionPort().needed_actions() if not any(fnmatch.fnmatchcase(n, g) for g in allowed)]
    wildcards_only = {"cloudfront:UntagResource"}  # granted on distribution/* (the only resource it has)
    assert set(missing) <= wildcards_only, missing


def test_catalog_kinds_are_ids_the_port_accepts():
    for spec in AwsActionPort().catalog():
        assert spec.consequence and spec.title
        if spec.destructive:
            assert spec.typed_confirmation


@pytest.mark.parametrize("rid,kind", [("i-0abc1234def567890", "ec2:volume"), ("../etc", "ec2:instance"), ("arn:aws:rds:x", "ec2:instance"),
                                       ("i-0abc1234def567890", "rds:db")])
def test_resource_ids_must_match_the_kind(ec2, rid, kind):
    with pytest.raises(a.ActionInvalid):
        PORT.perform(CREDS, _req("tags", kind, rid, tags_set={"k": "v"}))


# ── the service, over HTTP-level views, on a demo stack ───────────────────────────────────────

@pytest.fixture
def demo(orgs_on, settings, monkeypatch):
    settings.DEMO_MODE = True
    monkeypatch.setattr("api.views.discovery.customer_call_budget", lambda *a, **k: None)
    org = make_org()
    infra = make_infra(organization=org, is_mock=True, region="us-east-1")
    return org, infra


def _member(org, role):
    return token_user(org=org, account_id=add_member(org, role))


def _inventory(factory, org, infra):
    from api.views.discovery import infrastructure_inventory

    return call(factory, infrastructure_inventory, _member(org, "owner"), infra_id=str(infra.id), path="/x/?page_size=200").data


def _act(factory, user, infra, **body):
    from api.views.discovery import infrastructure_inventory_action

    return call(factory, infrastructure_inventory_action, user, method="post", data=body, infra_id=str(infra.id))


def _row(data, kind, **want):
    return next(i for i in data["items"] if i["kind"] == kind and all(i.get(k) == v for k, v in want.items()))


@pytest.mark.parametrize("role,allowed", [("owner", True), ("admin", True), ("developer", False), ("viewer", False)])
def test_only_owner_and_admin_can_act(factory, demo, role, allowed):
    org, infra = demo
    data = _inventory(factory, org, infra)
    row = _row(data, "ec2:instance", launchpad_managed=False, status="running")
    resp = _act(factory, _member(org, role), infra, action="reboot", kind=row["kind"], resource_id=row["id"], region=row["region"])
    assert (resp.status_code == 200) is allowed, resp.data
    if not allowed:
        assert resp.status_code == 403 and not CloudActionEvent.objects.exists()


def test_outsider_gets_a_404(factory, demo):
    org, infra = demo
    resp = _act(factory, _member(make_org(), "owner"), infra, action="reboot", kind="ec2:instance", resource_id="i-0abc1234def567890")
    assert resp.status_code == 404


def test_inventory_rows_carry_their_actions_and_the_catalog(factory, demo):
    org, infra = demo
    data = _inventory(factory, org, infra)
    assert data["can_act"] is True and {s["id"] for s in data["action_catalog"]} >= {"start", "stop", "reboot", "tags", "delete"}
    row = _row(data, "ec2:instance", launchpad_managed=False, status="running")
    enabled = {x["id"]: x["enabled"] for x in row["available_actions"]}
    assert enabled == {"start": False, "stop": True, "reboot": True, "tags": True}
    viewer = _member(org, "viewer")
    from api.views.discovery import infrastructure_inventory

    assert call(factory, infrastructure_inventory, viewer, infra_id=str(infra.id)).data["can_act"] is False


def test_demo_stop_changes_the_cached_row_and_writes_an_audit_event(factory, demo):
    org, infra = demo
    row = _row(_inventory(factory, org, infra), "ec2:instance", launchpad_managed=False, status="running")
    user = _member(org, "admin")
    resp = _act(factory, user, infra, action="stop", kind=row["kind"], resource_id=row["id"], region=row["region"])
    assert resp.status_code == 200 and resp.data["outcome"] == "done" and resp.data["simulated"] is True
    after = _row(_inventory(factory, org, infra), "ec2:instance", id=row["id"])
    assert after["status"] == "stopped"
    event = CloudActionEvent.objects.get()
    assert (event.action, event.resource_id, event.outcome, event.actor_role, event.simulated) == ("stop", row["id"], "done", "admin", True)
    assert event.actor_id == str(user.id) and str(infra.id) == event.infrastructure_id_text


def test_demo_tags_and_deletes_update_rows(factory, demo):
    org, infra = demo
    owner = _member(org, "owner")
    data = _inventory(factory, org, infra)
    vol = _row(data, "ec2:volume", launchpad_managed=False, status="available")
    resp = _act(factory, owner, infra, action="tags", kind=vol["kind"], resource_id=vol["id"], region=vol["region"],
                tags={"cost-center": "42"}, remove_tags=[])
    assert resp.status_code == 200
    assert _row(_inventory(factory, org, infra), "ec2:volume", id=vol["id"])["tags"]["cost-center"] == "42"
    wrong = _act(factory, owner, infra, action="delete", kind=vol["kind"], resource_id=vol["id"], region=vol["region"], confirm_name="no")
    assert wrong.status_code == 409 and wrong.data["code"] == "confirmation_mismatch"
    ok = _act(factory, owner, infra, action="delete", kind=vol["kind"], resource_id=vol["id"], region=vol["region"], confirm_name=vol["name"])
    assert ok.status_code == 200
    assert all(i["id"] != vol["id"] for i in _inventory(factory, org, infra)["items"])
    assert list(CloudActionEvent.objects.order_by("created_at").values_list("outcome", flat=True)) == ["done", "refused", "done"]


def test_a_managed_row_is_refused_and_audited(factory, demo):
    org, infra = demo
    data = _inventory(factory, org, infra)
    managed = next(i for i in data["items"] if i["launchpad_managed"] and any(x["id"] == "tags" for x in i["available_actions"]))
    assert all(not x["enabled"] and x["reason"] for x in managed["available_actions"])
    resp = _act(factory, _member(org, "owner"), infra, action="tags", kind=managed["kind"], resource_id=managed["id"],
                region=managed["region"], tags={"a": "b"})
    assert resp.status_code == 409 and resp.data["code"] == "managed"
    assert CloudActionEvent.objects.get().outcome == "refused"


def test_a_resource_the_inventory_never_listed_is_refused(factory, demo):
    org, infra = demo
    _inventory(factory, org, infra)
    resp = _act(factory, _member(org, "owner"), infra, action="stop", kind="ec2:instance", resource_id="i-0aaaaaaaaaaaaaaaa")
    assert resp.status_code == 409 and resp.data["code"] == "not_listed"


@pytest.mark.parametrize("body", [{}, {"action": "stop"}, {"action": "explode", "kind": "ec2:instance", "resource_id": "i-0abc1234def567890"}])
def test_bad_requests_are_400_or_refused_not_500(factory, demo, body):
    org, infra = demo
    _inventory(factory, org, infra)
    assert _act(factory, _member(org, "owner"), infra, **body).status_code in (400, 409)


def test_real_path_invalidates_the_snapshot_and_reports_denials(factory, orgs_on, settings, monkeypatch):
    settings.DEMO_MODE = False
    monkeypatch.setattr("api.views.discovery.customer_call_budget", lambda *a, **k: None)
    org = make_org()
    infra = make_infra(organization=org, region="us-east-2")
    from api.cloud_providers.aws.discovery_demo import demo_inventory
    from api.cloud_providers.discovery import DiscoveryScope
    from api.cloud_providers.registry import adapter_for
    from django.utils import timezone

    inventory = demo_inventory(adapter_for("aws").discovery_port(), infra, DiscoveryScope(regions=("us-east-2",)))
    DiscoverySnapshot.objects.create(infrastructure=infra, regions_key="us-east-2", payload=inventory.to_dict(), fetched_at=timezone.now())
    row = next(i for s in inventory.sections for i in s.items if i.kind == "ec2:instance" and not i.launchpad_managed)
    adapter = adapter_for("aws")
    monkeypatch.setattr(type(adapter), "action_credentials", lambda self, infra: CREDS)
    seen = []

    def perform(self, credentials, request):
        seen.append((credentials, request.action))
        if len(seen) == 2:
            raise a.ActionGrantMissing("Allow actions: Refresh policy", needs=("ec2:StopInstances",))
        return a.ActionResult("done", "stopping", row.name, "stopping")

    monkeypatch.setattr(AwsActionPort, "perform", perform)
    owner = _member(org, "owner")
    body = dict(action="stop", kind=row.kind, resource_id=row.id, region=row.region)
    ok = _act(factory, owner, infra, **body)
    assert ok.status_code == 200 and ok.data["simulated"] is False
    snapshot = DiscoverySnapshot.objects.get(infrastructure=infra)
    assert snapshot.fetched_at.year == 1970 and snapshot.payload["sections"]
    denied = _act(factory, owner, infra, **body)
    assert denied.status_code == 403 and denied.data["code"] == "grant_missing" and denied.data["needs"] == ["ec2:StopInstances"]
    assert [e.outcome for e in CloudActionEvent.objects.order_by("created_at")] == ["done", "denied"]
    assert not any(e.simulated for e in CloudActionEvent.objects.all())


def test_production_refuses_a_demo_infrastructure(factory, demo, monkeypatch):
    org, infra = demo
    monkeypatch.setattr("api.services.inventory_action_service.is_production_deploy", lambda: True)
    resp = _act(factory, _member(org, "owner"), infra, action="stop", kind="ec2:instance", resource_id="i-0abc1234def567890")
    assert resp.status_code == 409 and resp.data["code"] == "infrastructure_not_connected"
