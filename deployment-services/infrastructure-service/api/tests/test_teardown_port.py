"""TeardownPort contract: every provider adapter returns a port, the data types round-trip through
JSON (they live in NukeRun JSONFields and come back from customer-run verifier scripts), and the
tag contract spells each cloud's keys from catalog data."""
import json
import uuid
from types import SimpleNamespace

import pytest
from api.cloud_providers.registry import ADAPTERS
from api.cloud_providers.teardown import (
    Resource,
    SimulatedTeardown,
    TeardownContext,
    TeardownPort,
    TeardownUnavailable,
    UnavailableTeardown,
    VerifyReport,
)
from shared.cloud_catalog import PROVIDER_IDS
from shared.tag_contract import label_selector, required_keys, tags_for


def _infra(provider_id, is_mock=True):
    return SimpleNamespace(
        id=uuid.uuid4(), is_mock=is_mock, region="r1", cloud_provider=provider_id,
        environments=SimpleNamespace(first=lambda: SimpleNamespace(cluster_arn="c-1", vpc_id="v-1")),
    )


@pytest.mark.parametrize("provider_id", PROVIDER_IDS)
def test_every_adapter_returns_a_teardown_port_with_unique_steps(provider_id):
    port = ADAPTERS[provider_id].teardown(_infra(provider_id))
    assert isinstance(port, TeardownPort)
    keys = [step[0] for step in port.steps(TeardownContext(infra=None))]
    assert len(keys) == len(set(keys))
    assert keys.index("verify") < keys.index("revoke_access")


@pytest.mark.parametrize("provider_id", PROVIDER_IDS)
def test_simulated_teardown_walks_every_phase_and_emits_each_resource(provider_id):
    infra = _infra(provider_id)
    port = ADAPTERS[provider_id].teardown(infra)
    if port.legacy_nuke:
        pytest.skip("still driven by the pre-port Nuke pipeline")
    assert isinstance(port, SimulatedTeardown)
    emitted = []
    ctx = TeardownContext(infra=infra, mock=True, emit=emitted.append)

    inventory = port.inventory(ctx)
    assert {r.owner for r in inventory} == {"terraform", "access"}
    assert all(r.status == "present" for r in inventory)

    port.destroy(ctx)
    port.sweep(ctx)
    assert port.verify(ctx).ok
    port.revoke_access(ctx)
    assert port.verify_access_revoked(ctx).ok
    assert sorted(r.id for r in emitted) == sorted(r.id for r in inventory)
    assert all(r.status == "deleted" for r in emitted)


def test_unavailable_teardown_refuses_every_call():
    port = UnavailableTeardown("no real path")
    for method in (port.inventory, port.destroy, port.sweep, port.verify, port.revoke_access):
        with pytest.raises(TeardownUnavailable):
            method(TeardownContext(infra=None))


def test_resource_round_trips_json_and_keeps_the_legacy_type_key():
    resource = Resource(
        kind="ec2:natgateway", id="nat-1", location="us-east-2", usd_per_day=1.08, owner="sweep",
        manual_commands=["aws ec2 delete-nat-gateway --nat-gateway-id nat-1"], link="https://console",
    )
    data = json.loads(json.dumps(resource.to_dict()))
    assert data["type"] == "ec2:natgateway"
    assert Resource.from_dict(data) == resource
    assert Resource.from_dict({"type": "iam_role", "id": "r", "reason": "still present"}).kind == "iam_role"


def test_resource_rejects_unknown_owner_or_status():
    with pytest.raises(ValueError):
        Resource(kind="k", id="i", owner="nobody")
    with pytest.raises(ValueError):
        Resource(kind="k", id="i", status="gone")


def test_verify_report_ok_ignores_retained_but_counts_their_cost():
    retained = Resource(kind="rds:snapshot", id="s", status="retained", usd_per_day=0.5)
    report = VerifyReport(leftovers=[retained], checked_scopes=["us-east-2"])
    assert report.ok
    assert report.usd_per_day_total == 0.5

    present = Resource(kind="ec2:eip", id="e", usd_per_day=0.12)
    assert not VerifyReport(leftovers=[retained, present]).ok


def test_verify_report_is_not_ok_while_a_scope_is_unchecked():
    assert not VerifyReport(checked_scopes=["us-east-2"], unchecked_scopes=["us-east-1"]).ok


def test_verify_report_round_trips_from_a_customer_script():
    report = VerifyReport(
        leftovers=[Resource(kind="k8s:namespace", id="launchpad", status="manual", billable=False)],
        checked_scopes=["namespace/launchpad"], checker="customer_script",
    )
    assert VerifyReport.from_dict(json.loads(json.dumps(report.to_dict()))) == report


def test_tag_contract_spells_keys_per_cloud():
    infra_id = "0193a6f2-7c4e-7d11-9a3b-5f2e8c1d4b60"
    assert tags_for("aws", infra_id) == {"launchpad:infra": infra_id, "launchpad:managed": "true"}
    assert tags_for("gcp", infra_id) == {"launchpad-infra": infra_id, "launchpad-managed": "true"}
    assert tags_for("azure", infra_id, app_id="a")["launchpad-app"] == "a"
    assert label_selector("byo", infra_id) == f"launchpad.dev/infra={infra_id},launchpad.dev/managed=true"
    for provider_id in PROVIDER_IDS:
        assert len(required_keys(provider_id)) == 2
    with pytest.raises(ValueError):
        tags_for("nope", infra_id)
