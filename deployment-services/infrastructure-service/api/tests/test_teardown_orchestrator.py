"""Generic teardown orchestration: the state machine over a provider's TeardownPort, resumable
steps, access kept while anything is left, Retryable backoff, policy-refresh mapping, Launchpad
data purge, the "nothing left" certificate, and the read-only dry-run plan."""
import uuid
from unittest.mock import MagicMock, patch

import pytest
from api.cloud_providers.teardown import (
    AccessRequired,
    Resource,
    Retryable,
    TeardownPort,
    VerifyReport,
)
from rest_framework.test import APIRequestFactory, force_authenticate

APPS_OK = {"deleted_count": 0, "errors": [], "log_groups": []}


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr("api.services.nuke_service.InfraQueue", MagicMock())
    monkeypatch.setattr("api.services.nuke_worker.NotificationService", MagicMock())
    monkeypatch.setattr("api.services.notification.NotificationService.send_destroy_success", MagicMock())
    monkeypatch.setattr("api.services.nuke_worker._nuke_applications", lambda infra_id: APPS_OK)
    monkeypatch.setattr("api.services.teardown_orchestrator.application_inventory", lambda infra_id: [])
    monkeypatch.setattr("api.services.teardown_orchestrator.time.sleep", lambda s: None)


@pytest.fixture
def make_infra(db):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    def _make(provider="gcp", is_mock=True, name="demo-infra"):
        owner = User.objects.create(
            id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@example.com", user_name="t", role="super_admin",
        )
        infra = Infrastructure.objects.create(
            user=owner, name=name, cloud_provider=provider, max_cpu=1024, max_memory=512,
            code="proj-1", region="us-central1", is_mock=is_mock, is_cloud_authenticated=True,
        )
        Environment.objects.create(infrastructure=infra, status="ACTIVE", cluster_arn="run-svc", vpc_id="net-1")
        return owner, infra
    return _make


def _request(method, user, infra_id, path="", data=None):
    from api.views.nuke import infrastructure_nuke, infrastructure_nuke_plan

    factory = APIRequestFactory()
    url = f"/api/v1/infrastructures/{infra_id}/nuke/{path}"
    request = factory.post(url, data, format="json") if method == "post" else factory.get(url, data)
    force_authenticate(request, user=user)
    view = infrastructure_nuke_plan if path == "plan/" else infrastructure_nuke
    return view(request, infra_id=infra_id)


def _run(infra_id):
    from api.services.nuke_worker import NukeWorker

    NukeWorker.run(str(infra_id))


def _latest_run(infra_id):
    from api.models.nuke_run import NukeRun

    return NukeRun.objects.filter(infrastructure_id=infra_id).order_by("-created_at").first()


class FakePort(TeardownPort):
    def __init__(self, verify_reports=None, destroy_effects=None, revoke=None):
        self.calls = []
        self.verify_reports = list(verify_reports or [VerifyReport(checked_scopes=["proj-1"])])
        self.destroy_effects = list(destroy_effects or [])
        self.revoke = revoke

    def inventory(self, ctx):
        self.calls.append("inventory")
        return [Resource(kind="gcp:run_service", id="svc", usd_per_day=1.5)]

    def destroy(self, ctx):
        self.calls.append("destroy")
        if self.destroy_effects:
            effect = self.destroy_effects.pop(0)
            if isinstance(effect, Exception):
                raise effect
        deleted = Resource(kind="gcp:run_service", id="svc").with_status("deleted")
        ctx.emit(deleted)
        return [deleted]

    def sweep(self, ctx):
        self.calls.append("sweep")
        return []

    def verify(self, ctx):
        self.calls.append("verify")
        return self.verify_reports.pop(0) if len(self.verify_reports) > 1 else self.verify_reports[0]

    def revoke_access(self, ctx):
        self.calls.append("revoke_access")
        return self.revoke or [Resource(kind="gcp:wif_pool", id="pool", owner="access", billable=False).with_status("deleted")]


def _use_port(monkeypatch, port, simulated=False):
    from api.cloud_providers.registry import ADAPTERS

    monkeypatch.setattr(type(ADAPTERS["gcp"]), "teardown", lambda self, infra: port)
    monkeypatch.setattr(type(ADAPTERS["gcp"]), "teardown_is_simulated", staticmethod(lambda infra: simulated))


def test_demo_infrastructure_runs_the_whole_state_machine_and_issues_a_certificate(make_infra):
    from api.models.infrastructure import Infrastructure

    owner, infra = make_infra()
    assert _request("post", owner, str(infra.id), data={"confirm_name": "demo-infra"}).status_code == 202
    _run(infra.id)

    run = _latest_run(infra.id)
    assert run.status == "COMPLETED"
    assert run.phase == "DELETED"
    assert [s["key"] for s in run.steps] == [
        "apps", "custom_domains", "destroy", "sweep", "verify", "revoke_access", "verify_access_revoked", "purge_data",
    ]
    assert all(s["status"] == "success" for s in run.steps)
    assert {r["status"] for r in run.resources} == {"deleted"}
    certificate = run.report["certificate"]
    assert certificate["nothing_billable_left"] and certificate["access_removed"] and certificate["simulated"]
    assert not Infrastructure.objects.filter(id=infra.id).exists()

    status = _request("get", owner, str(infra.id))
    assert status.data["report"]["certificate"]["infrastructure_name"] == "demo-infra"


def test_leftovers_stop_before_access_is_revoked_and_keep_the_sealed_credential(make_infra, monkeypatch):
    from api.models.infrastructure import Infrastructure

    owner, infra = make_infra(is_mock=False)
    Infrastructure.objects.filter(id=infra.id).update(provider_credential="enc:v1:sealed")
    nat = Resource(kind="gcp:router_nat", id="nat-1", usd_per_day=1.08, manual_commands=["gcloud compute routers nats delete nat-1"])
    port = FakePort(verify_reports=[VerifyReport(leftovers=[nat], checked_scopes=["proj-1"])])
    _use_port(monkeypatch, port)

    _request("post", owner, str(infra.id), data={"confirm_name": "demo-infra"})
    _run(infra.id)

    run = _latest_run(infra.id)
    assert run.status == "FAILED" and run.phase == "VERIFYING"
    assert "revoke_access" not in port.calls
    assert run.leftovers[0]["manual_commands"] == ["gcloud compute routers nats delete nat-1"]
    assert run.report["verify"]["usd_per_day_total"] == 1.08
    assert Infrastructure.objects.get(id=infra.id).provider_credential == "enc:v1:sealed"


def test_a_retry_resumes_after_successful_resumable_steps(make_infra, monkeypatch):
    owner, infra = make_infra(is_mock=False)
    leftover = Resource(kind="gcp:router_nat", id="nat-1")
    port = FakePort(verify_reports=[VerifyReport(leftovers=[leftover]), VerifyReport(checked_scopes=["proj-1"])])
    _use_port(monkeypatch, port)

    _request("post", owner, str(infra.id), data={"confirm_name": "demo-infra"})
    _run(infra.id)
    assert _latest_run(infra.id).status == "FAILED"

    assert _request("post", owner, str(infra.id), data={"confirm_name": "demo-infra"}).status_code == 202
    _run(infra.id)
    assert _latest_run(infra.id).status == "COMPLETED"
    assert port.calls.count("destroy") == 1
    assert port.calls.count("sweep") == 2


def test_retryable_is_retried_with_backoff(make_infra, monkeypatch):
    owner, infra = make_infra(is_mock=False)
    port = FakePort(destroy_effects=[Retryable("ENIs draining", retry_after=5), Retryable("still draining")])
    _use_port(monkeypatch, port)

    _request("post", owner, str(infra.id), data={"confirm_name": "demo-infra"})
    _run(infra.id)
    assert port.calls.count("destroy") == 3
    assert _latest_run(infra.id).status == "COMPLETED"


def test_access_required_maps_to_policy_refresh(make_infra, monkeypatch):
    owner, infra = make_infra(is_mock=False)
    _use_port(monkeypatch, FakePort(destroy_effects=[AccessRequired("denied compute.routers.delete")]))

    _request("post", owner, str(infra.id), data={"confirm_name": "demo-infra"})
    _run(infra.id)
    run = _latest_run(infra.id)
    assert run.status == "FAILED"
    assert run.step("destroy")["status"] == "policy_refresh_required"


def test_customer_side_access_removal_completes_with_manual_steps_on_the_certificate(make_infra, monkeypatch):
    owner, infra = make_infra(is_mock=False)
    manual = Resource(
        kind="gcp:wif_pool", id="pool", owner="access", billable=False, status="manual",
        manual_commands=["bash delete_gcp_service_account.sh"],
    )
    _use_port(monkeypatch, FakePort(revoke=[manual]))

    _request("post", owner, str(infra.id), data={"confirm_name": "demo-infra"})
    _run(infra.id)
    certificate = _latest_run(infra.id).report["certificate"]
    assert certificate["nothing_billable_left"]
    assert not certificate["access_removed"]
    assert certificate["manual"][0]["manual_commands"] == ["bash delete_gcp_service_account.sh"]


def test_failed_resource_fails_the_step(make_infra, monkeypatch):
    owner, infra = make_infra(is_mock=False)
    port = FakePort()
    port.sweep = lambda ctx: [Resource(kind="gcp:disk", id="d", status="failed", reason="in use")]
    _use_port(monkeypatch, port)

    _request("post", owner, str(infra.id), data={"confirm_name": "demo-infra"})
    _run(infra.id)
    run = _latest_run(infra.id)
    assert run.status == "FAILED" and run.step("sweep")["status"] == "failed"
    assert run.leftovers[0]["id"] == "d"


def test_plan_lists_everything_and_mutates_nothing(make_infra, monkeypatch):
    from api.models.nuke_run import NukeRun

    owner, infra = make_infra(is_mock=False)
    port = FakePort()
    _use_port(monkeypatch, port)
    monkeypatch.setattr("api.services.teardown_orchestrator.application_inventory", lambda infra_id: [{
        "app_id": "a", "name": "web", "image_repository": "r", "tags": ["t1"],
        "repository_url": "https://github.com/acme/web.git", "webhook_configured": True,
    }])

    resp = _request("get", owner, str(infra.id), path="plan/")
    assert resp.status_code == 200
    kinds = [r["kind"] for r in resp.data["resources"]]
    assert kinds == ["gcp:run_service", "github:webhook", "launchpad:infrastructure"]
    assert resp.data["resources"][1]["link"] == "https://github.com/acme/web/settings/hooks"
    assert resp.data["usd_per_day"] == 1.5
    assert port.calls == ["inventory"]
    assert not NukeRun.objects.filter(infrastructure_id=infra.id).exists()


def test_aws_plan_prices_recorded_rows_from_the_catalog_and_carries_the_estimate(make_infra):
    """Real run (lp-real-e2e): the Delete-everything dialog said '$0.00 per day' and 'cost unknown' for every
    row of an AWS environment billing about $2 a day (NAT gateway, load balancer, public IPs)."""
    from api.models.environment import Environment

    owner, infra = make_infra(provider="aws", is_mock=True)
    Environment.objects.filter(infrastructure=infra).update(
        cluster_arn="arn:aws:ecs:us-east-1:123456789012:cluster/c", alb_arn="arn:aws:elasticloadbalancing:us-east-1:"
        "123456789012:loadbalancer/app/lb/1", ecr_repository_url="123456789012.dkr.ecr.us-east-1.amazonaws.com/r",
        vpc_id="vpc-1", cdn_distribution_id="E123")

    resp = _request("get", owner, str(infra.id), path="plan/")
    assert resp.status_code == 200, resp.data
    rows = {r["kind"]: r for r in resp.data["resources"]}
    assert rows["aws:alb_arn"]["billable"] is True and rows["aws:alb_arn"]["usd_per_day"] == 0.54
    assert rows["aws:ecr_repository_url"]["usd_per_day"] == 0.01
    assert rows["aws:vpc_id"]["billable"] is False and rows["aws:cluster_arn"]["billable"] is False
    assert rows["aws:cdn_distribution_id"]["billable"] is True
    assert resp.data["usd_per_day"] == 0.55
    estimate = resp.data["estimate"]
    assert estimate["usd_per_day"] >= 1.98
    assert any("NAT" in item["label"] for item in estimate["items"])


def test_a_provider_without_a_real_teardown_is_refused(make_infra):
    owner, infra = make_infra(is_mock=False)
    resp = _request("post", owner, str(infra.id), data={"confirm_name": "demo-infra"})
    assert resp.status_code == 409
    assert "no real teardown" in resp.data["error"]


def test_retaining_snapshots_is_refused_where_unsupported(make_infra):
    owner, infra = make_infra(provider="aws", is_mock=False)
    resp = _request("post", owner, str(infra.id), data={"confirm_name": "demo-infra", "retain_snapshots": True})
    assert resp.status_code == 409
    assert "snapshots" in resp.data["error"]


def test_aws_keeps_the_legacy_pipeline_and_gets_a_certificate(make_infra):
    owner, infra = make_infra(provider="aws", is_mock=True)
    resp = _request("post", owner, str(infra.id), data={"confirm_name": "demo-infra"})
    assert resp.status_code == 202
    assert resp.data["steps"][0]["key"] == "apps"
    with patch("api.services.terraform_worker.TerraformWorker.destroy") as destroy, \
         patch("api.cloud_providers.aws.teardown.nuke._nuke_applications",
               return_value={"deleted_count": 0, "errors": [], "log_groups": []}):
        destroy.side_effect = lambda infra_id, nuke=False, **_: __import__(
            "api.models.environment", fromlist=["Environment"]
        ).Environment.objects.filter(infrastructure_id=infra_id).update(status="DESTROYED")
        _run(infra.id)
    run = _latest_run(infra.id)
    assert run.status == "COMPLETED", run.steps
    assert run.phase == "DELETED"
    assert run.report["certificate"]["nothing_billable_left"]


def test_customer_only_leftovers_complete_the_run_and_land_on_the_certificate(make_infra, monkeypatch):
    """BYO: the namespace and Retain volumes only the customer can delete. Keeping Launchpad's
    access would not help, so the run completes and the certificate lists them."""
    owner, infra = make_infra(is_mock=False)
    namespace = Resource(kind="k8s:namespace", id="launchpad", status="manual", billable=False,
                         manual_commands=["bash delete_k8s_service_account.sh"])
    volume = Resource(kind="k8s:persistentvolume", id="pv-1", status="manual", usd_per_day=0.33)
    port = FakePort(verify_reports=[VerifyReport(leftovers=[namespace, volume], checked_scopes=["namespace/launchpad"])])
    port.verify_access_revoked = lambda ctx: VerifyReport(leftovers=[namespace], checked_scopes=["token"])
    _use_port(monkeypatch, port)

    _request("post", owner, str(infra.id), data={"confirm_name": "demo-infra"})
    _run(infra.id)
    run = _latest_run(infra.id)
    assert run.status == "COMPLETED", run.steps
    assert "revoke_access" in port.calls
    certificate = run.report["certificate"]
    assert not certificate["nothing_billable_left"]
    assert not certificate["access_removed"]
    assert certificate["usd_per_day_remaining"] == 0.33
    assert {m["id"] for m in certificate["manual"]} == {"launchpad", "pv-1"}


def test_a_port_that_cannot_sign_in_asks_for_the_customer_script(make_infra, monkeypatch):
    from api.cloud_providers.teardown import TeardownUnavailable

    owner, infra = make_infra(is_mock=False)
    _use_port(monkeypatch, FakePort(destroy_effects=[TeardownUnavailable("no keyless identity; run delete_gcp_launchpad.sh")]))
    _request("post", owner, str(infra.id), data={"confirm_name": "demo-infra"})
    _run(infra.id)
    run = _latest_run(infra.id)
    assert run.status == "FAILED"
    assert run.step("destroy")["status"] == "customer_action_required"
    assert "delete_gcp_launchpad.sh" in run.step("destroy")["detail"]


def test_plan_answers_409_when_the_port_cannot_sign_in(make_infra, monkeypatch):
    from api.cloud_providers.teardown import TeardownUnavailable

    owner, infra = make_infra(is_mock=False)
    port = FakePort()

    def refuse(ctx):
        raise TeardownUnavailable("consent removed")

    port.inventory = refuse
    _use_port(monkeypatch, port)
    resp = _request("get", owner, str(infra.id), path="plan/")
    assert resp.status_code == 409 and "consent removed" in resp.data["error"]
