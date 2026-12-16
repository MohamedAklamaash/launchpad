"""ByoTeardown (byo/teardown.py) against an in-memory namespace behind the ClusterOps port."""
from contextlib import contextmanager

import pytest
from api.cloud_providers.byo.ops import ClusterObject, Forbidden
from api.tests.test_byo_kubernetes import _env, _onboarded  # noqa: F401

pytestmark = pytest.mark.django_db
SA = "ServiceAccount/launchpad-deployer"


class _Namespace:
    """A namespace's objects; deletes of an object with finalizers leave it terminating until
    `finish()` (what a controller does)."""

    def __init__(self, objects):
        self.objects = {(o.kind, o.name): o for o in objects}
        self.deleted = []
        self.forbid = set()
        self.token_valid = True
        self.namespace = "launchpad"

    def list(self, kind):
        if ("list", kind) in self.forbid:
            raise Forbidden("list", kind)
        return [o for (k, _), o in self.objects.items() if k == kind]

    def get(self, kind, name):
        return self.objects.get((kind, name))

    def delete(self, kind, name):
        if ("delete", kind) in self.forbid:
            raise Forbidden("delete", kind)
        obj = self.objects.get((kind, name))
        if obj is None:
            return "absent"
        self.deleted.append(f"{kind}/{name}")
        if kind == "serviceaccounts":
            self.token_valid = False
            self.objects = {key: o for key, o in self.objects.items() if SA not in o.owners and key != (kind, name)}
        elif obj.finalizers:
            self.objects[(kind, name)] = ClusterObject(**{**obj.__dict__, "terminating": True})
        else:
            del self.objects[(kind, name)]
        return "deleted"

    def finish(self):
        self.objects = {key: o for key, o in self.objects.items() if not o.terminating}

    def credential_accepted(self):
        return self.token_valid


def _cluster():
    return _Namespace([
        ClusterObject("deployments", "web"),
        ClusterObject("services", "web"),
        ClusterObject("services", "web-public", service_type="LoadBalancer",
                      finalizers=("service.kubernetes.io/load-balancer-cleanup",)),
        ClusterObject("ingresses", "web"),
        ClusterObject("configmaps", "web-nginx"),
        ClusterObject("configmaps", "kube-root-ca.crt"),
        ClusterObject("networkpolicies", "allow-serving-port"),
        ClusterObject("persistentvolumeclaims", "data", storage="30Gi", volume_name="pv-data"),
        ClusterObject("statefulsets", "cache"),
        ClusterObject("serviceaccounts", "default"),
        ClusterObject("serviceaccounts", "launchpad-deployer"),
        ClusterObject("deployments", "launchpad-agent", owners=(SA,)),
        ClusterObject("configmaps", "launchpad-agent", owners=(SA,)),
    ])


@pytest.fixture
def setup(monkeypatch):
    from api.cloud_providers.registry import adapter_for
    from api.cloud_providers.teardown import TeardownContext

    infra = _onboarded()
    cluster = _cluster()
    adapter = adapter_for("byo")

    @contextmanager
    def ops(_infra):
        yield cluster

    monkeypatch.setattr(adapter, "cluster_ops", ops)
    emitted = []
    ctx = TeardownContext(infra=infra, emit=emitted.append, app_artifacts=[
        {"app_id": "a1", "name": "web", "image_repository": "", "tags": ["sha-1", "sha-2"]}])
    return adapter.teardown(infra), ctx, cluster, emitted


def test_real_infra_gets_the_byo_port_and_mock_the_simulated_one(settings):
    from api.cloud_providers.byo.teardown import ByoTeardown
    from api.cloud_providers.registry import adapter_for
    from api.cloud_providers.teardown import SimulatedTeardown, TeardownContext
    from api.tests.test_byo_kubernetes import _infra

    infra = _onboarded()
    assert isinstance(adapter_for("byo").teardown(infra), ByoTeardown)
    mock, _ = _infra(is_mock=True)
    port = adapter_for("byo").teardown(mock)
    assert isinstance(port, SimulatedTeardown)
    kinds = {r.kind for r in port.inventory(TeardownContext(infra=mock))}
    assert kinds == {"byo:namespace-contents", "byo:serviceaccount"}


def test_inventory_lists_everything_with_costs_and_changes_nothing(setup):
    port, ctx, cluster, _ = setup
    before = dict(cluster.objects)
    resources = {r.id: r for r in port.inventory(ctx)}
    assert cluster.objects == before and cluster.deleted == []
    lb = resources["launchpad/services/web-public"]
    assert lb.billable and lb.usd_per_day == 0.60
    assert not resources["launchpad/services/web"].billable
    claim = resources["launchpad/persistentvolumeclaims/data"]
    assert claim.billable and claim.usd_per_day == 0.11 and "pv-data" in claim.reason
    assert "launchpad/configmaps/kube-root-ca.crt" not in resources
    assert "launchpad/deployments/launchpad-agent" not in resources
    assert resources["launchpad/serviceaccounts/launchpad-deployer"].owner == "access"
    assert {r.status for r in resources.values() if r.kind in ("byo:namespace", "byo:retained-volumes")} == {"manual"}
    images = [r for r in resources.values() if r.kind == "byo:image"]
    assert {r.id for r in images} == {"ghcr.io/acme/launchpad:sha-1", "ghcr.io/acme/launchpad:sha-2"}


def test_destroy_releases_load_balancers_first_waits_then_completes(setup):
    from api.cloud_providers.teardown import Retryable

    port, ctx, cluster, emitted = setup
    with pytest.raises(Retryable, match="web-public"):
        port.destroy(ctx)
    assert cluster.deleted[:3] == ["ingresses/web", "services/web-public", "services/web"]
    assert cluster.deleted[-1] == "persistentvolumeclaims/data"
    assert "deployments/launchpad-agent" not in cluster.deleted and "serviceaccounts/default" not in cluster.deleted
    assert {r.status for r in emitted} == {"deleted"}
    cluster.finish()
    port.destroy(ctx)
    report = port.verify(ctx)
    assert report.ok and report.leftovers == ()
    remaining = sorted(f"{k}/{n}" for k, n in cluster.objects)
    assert remaining == ["configmaps/kube-root-ca.crt", "configmaps/launchpad-agent", "deployments/launchpad-agent",
                         "serviceaccounts/default", "serviceaccounts/launchpad-deployer"]


def test_verify_reports_what_is_left_and_why(setup):
    port, ctx, cluster, _ = setup
    report = port.verify(ctx)
    assert not report.ok
    assert report.usd_per_day_total == 0.71
    cluster.delete("services", "web-public")
    held = next(r for r in port.verify(ctx).leftovers if r.name == "web-public")
    assert "service.kubernetes.io/load-balancer-cleanup" in held.reason


def test_an_old_policy_asks_for_a_refresh_or_the_customer_script(setup):
    from api.cloud_providers.teardown import AccessRequired

    port, ctx, cluster, _ = setup
    cluster.forbid = {("list", "persistentvolumeclaims")}
    with pytest.raises(AccessRequired) as caught:
        port.inventory(ctx)
    assert "Refresh policy" in str(caught.value) and "delete_k8s_service_account.sh" in str(caught.value)
    assert cluster.deleted == []


def test_revoke_deletes_the_service_account_and_its_owned_objects(setup):
    port, ctx, cluster, _ = setup
    [revoked] = port.revoke_access(ctx)
    assert revoked.status == "deleted" and revoked.owner == "access"
    assert ("deployments", "launchpad-agent") not in cluster.objects
    report = port.verify_access_revoked(ctx)
    assert "HTTP 401" in report.checked_scopes[0]
    assert {r.kind for r in report.leftovers} == {"byo:namespace", "byo:retained-volumes"}
    assert all(r.status == "manual" and r.manual_commands for r in report.leftovers)
    assert not report.ok


def test_revoke_is_idempotent_once_the_token_is_rejected(setup, monkeypatch):
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.services import provisioning_messages as msg

    port, ctx, cluster, _ = setup

    def rejected(kind, name):
        raise ProvisioningUnavailable(msg.BYO_TOKEN_REJECTED)

    monkeypatch.setattr(cluster, "delete", rejected)
    assert port.revoke_access(ctx)[0].status == "deleted"


def test_revoke_on_policy_v1_is_a_manual_step(setup):
    port, ctx, cluster, _ = setup
    cluster.forbid = {("delete", "serviceaccounts")}
    [manual] = port.revoke_access(ctx)
    assert manual.status == "manual"
    assert any("delete serviceaccount,rolebinding,role launchpad-deployer" in c for c in manual.manual_commands)


def test_access_not_yet_rejected_is_retried(setup):
    from api.cloud_providers.teardown import Retryable

    port, ctx, _, _ = setup
    with pytest.raises(Retryable):
        port.verify_access_revoked(ctx)


@pytest.mark.parametrize(("storage", "usd"), [("30Gi", 0.11), ("500Mi", 0.0), ("1Ti", 3.67), ("10G", 0.03), ("bad", None)])
def test_volume_cost(storage, usd):
    from api.cloud_providers.byo.teardown import volume_usd_per_day

    assert volume_usd_per_day(storage) == usd


def test_an_unreachable_cluster_or_offline_agent_is_not_a_proof(setup, monkeypatch):
    from api.cloud_providers.adapters.base import ProvisioningUnavailable
    from api.cloud_providers.teardown import Retryable

    port, ctx, cluster, _ = setup

    def offline():
        raise ProvisioningUnavailable("The Launchpad agent in your cluster has not checked in")

    monkeypatch.setattr(cluster, "credential_accepted", offline)
    with pytest.raises(Retryable, match="not checked in"):
        port.verify_access_revoked(ctx)


def test_cluster_wide_discovery_access_is_a_manual_free_step(setup):
    from api.models.infrastructure import Infrastructure

    port, ctx, _, _ = setup
    identity = {**ctx.infra.provider_identity, "discovery_scope": "cluster"}
    Infrastructure.objects.filter(id=ctx.infra.id).update(provider_identity=identity)
    ctx.infra.refresh_from_db()
    port.revoke_access(ctx)
    report = port.verify_access_revoked(ctx)
    [discovery] = [r for r in report.leftovers if r.kind == "byo:clusterrolebinding"]
    assert (discovery.name, discovery.status, discovery.billable) == ("launchpad-discovery", "manual", False)
    assert discovery.manual_commands[0] == "kubectl delete clusterrolebinding,clusterrole launchpad-discovery"


def test_namespace_scoped_discovery_adds_no_cluster_step(setup):
    port, ctx, _, _ = setup
    port.revoke_access(ctx)
    assert "byo:clusterrolebinding" not in {r.kind for r in port.verify_access_revoked(ctx).leftovers}


def _agent_mode(ctx):
    from api.models.infrastructure import Infrastructure

    identity = {**ctx.infra.provider_identity, "connect_mode": "agent", "agent_token_hash": "h" * 64}
    Infrastructure.objects.filter(id=ctx.infra.id).update(provider_identity=identity)
    ctx.infra.refresh_from_db()


def test_agent_mode_revoke_forgets_the_agent_so_the_transport_answers_401(setup):
    from api.cloud_providers.byo.agent import AgentTransport
    from api.cloud_providers.byo.ops import ClusterOps

    port, ctx, _, _ = setup
    _agent_mode(ctx)
    results = port.revoke_access(ctx)
    assert [(r.kind, r.status) for r in results] == [("byo:serviceaccount", "deleted"), ("byo:agent-token", "deleted")]
    ctx.infra.refresh_from_db()
    assert "agent_token_hash" not in ctx.infra.provider_identity
    assert ctx.infra.provider_identity["connect_mode"] == "agent"
    assert ctx.infra.provider_credential, "the sealed credential is the orchestrator's purge step, not revoke's"
    assert ClusterOps(AgentTransport(ctx.infra), "launchpad").credential_accepted() is False
    # A resumed revoke: the agent's token is gone, so every call is a 401 and revoke is a no-op.
    assert [r.status for r in port.revoke_access(ctx)] == ["deleted", "deleted"]


def test_agent_offline_during_revoke_still_forgets_and_leaves_a_manual_step(setup, monkeypatch):
    from api.cloud_providers.adapters.base import ProvisioningUnavailable

    port, ctx, cluster, _ = setup
    _agent_mode(ctx)
    forgotten = []
    monkeypatch.setattr("api.cloud_providers.byo.agent.forget", lambda infra: forgotten.append(infra.id))

    def offline(kind, name):
        raise ProvisioningUnavailable("The Launchpad agent in your cluster has not checked in")

    monkeypatch.setattr(cluster, "delete", offline)
    sa, token = port.revoke_access(ctx)
    assert (sa.status, token.status) == ("manual", "deleted")
    assert "not answering" in sa.reason and any("delete serviceaccount launchpad-deployer" in c for c in sa.manual_commands)
    assert forgotten == [ctx.infra.id]


def test_direct_mode_unreachable_cluster_during_revoke_raises(setup, monkeypatch):
    from api.cloud_providers.adapters.base import ProvisioningUnavailable

    port, ctx, cluster, _ = setup

    def unreachable(kind, name):
        raise ProvisioningUnavailable("The cluster's API server did not answer over HTTPS within the timeout")

    monkeypatch.setattr(cluster, "delete", unreachable)
    with pytest.raises(ProvisioningUnavailable):
        port.revoke_access(ctx)
