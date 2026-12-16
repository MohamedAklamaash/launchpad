"""Real-cluster lane: bring-your-own teardown through the real orchestrator, with only the scripted
namespace-scoped token.

Skipped unless deploy/k8s-kind/run-kind-lane.sh set LAUNCHPAD_BYO_TEARDOWN_LANE after seeding the
namespace with a Deployment, a LoadBalancer Service (MetalLB), and claims on a Delete and a Retain
StorageClass. The dry-run plan changes nothing; then NukeService.start_nuke + NukeWorker.run drive
the generic TeardownOrchestrator over ByoTeardown and the real ClusterOps transport (pinned
address, verified TLS): destroy empties the namespace (load balancers first), verify is clean,
revoking deletes the ServiceAccount, the cluster then rejects the token with 401, purge_data wipes
the sealed credential and the infrastructure row goes. What the token cannot do (the namespace,
the Retain volume, the --discovery ClusterRoleBinding) comes back as manual certificate items; the
lane runs the customer script for those.

The orchestrator's `apps` step calls application-service over HTTP, which does not run in this
lane, so it is stubbed here; application-service's own lane (test_byo_kind_lane.py there) runs
the code behind that endpoint against the same cluster.
"""
import json
import os
from unittest.mock import MagicMock

import pytest
from api.tests.test_byo_kind_lane import _onboarded, lane  # noqa: F401

LANE = os.environ.get("LAUNCHPAD_BYO_TEARDOWN_LANE", "")
OUT = os.environ.get("LAUNCHPAD_BYO_TEARDOWN_OUT", "")
STEPS = ["apps", "custom_domains", "destroy", "sweep", "verify", "revoke_access", "verify_access_revoked", "purge_data"]

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(not (LANE and OUT and os.environ.get("LAUNCHPAD_BYO_CALLBACK")),
                       reason="needs the kind lane (deploy/k8s-kind/run-kind-lane.sh)"),
]


@pytest.fixture
def orchestrated(monkeypatch):
    """Everything outside infrastructure-service and the cluster: application-service, the queue,
    notifications. Nothing that touches the cluster is replaced."""
    apps_calls = []
    monkeypatch.setattr("api.services.nuke_worker._nuke_applications",
                        lambda infra_id: apps_calls.append(infra_id) or {"deleted_count": 0, "errors": []})
    monkeypatch.setattr("api.services.teardown_orchestrator.applications_or_empty", lambda infra_id: [])
    monkeypatch.setattr("api.services.nuke_service.InfraQueue", MagicMock())
    monkeypatch.setattr("api.services.nuke_service.orgs_enabled", lambda: False)
    monkeypatch.setattr("api.services.notification.NotificationService.send_destroy_success",
                        lambda *a, **k: None, raising=False)
    monkeypatch.setattr("api.services.nuke_worker.NukeWorker._notify_failure", lambda *a, **k: None)
    return apps_calls


@pytest.mark.usefixtures("lane")
def test_orchestrated_teardown_empties_the_namespace_revokes_access_and_purges(orchestrated):
    from api.cloud_providers.registry import adapter_for
    from api.cloud_providers.teardown import TeardownOptions
    from api.models.infrastructure import Infrastructure
    from api.models.nuke_run import NukeRun
    from api.services.nuke_service import NukeService
    from api.services.nuke_worker import NukeWorker
    from api.services.teardown_orchestrator import plan

    infra, payload = _onboarded()
    infra_id, namespace = str(infra.id), payload["identity"]["namespace"]
    discovery = adapter_for("byo").discovery_scope(infra) == "cluster"

    first, second = plan(infra, TeardownOptions()), plan(infra, TeardownOptions())
    assert first["resources"] == second["resources"], "the dry-run plan must not change anything"
    planned = {r["id"]: r for r in first["resources"]}
    assert planned[f"{namespace}/services/lane-lb"]["billable"]
    for claim in ("lane-data", "lane-keep"):
        assert planned[f"{namespace}/persistentvolumeclaims/{claim}"]["billable"]
    assert f"{namespace}/deployments/lane-app" in planned
    assert first["usd_per_day"] >= 0.6, first["usd_per_day"]  # the LoadBalancer; 1 GiB claims round to $0.00/day

    NukeService().start_nuke(infra.user_id, infra_id, confirm_name=infra.name)
    NukeWorker.run(infra_id)

    run = NukeRun.objects.filter(infrastructure_id=infra_id).latest("created_at")
    assert (run.status, run.phase) == ("COMPLETED", "DELETED"), (run.status, run.phase, run.steps, run.leftovers)
    assert [s["key"] for s in run.steps] == STEPS
    assert {s["key"]: s["status"] for s in run.steps} == dict.fromkeys(STEPS, "success"), run.steps
    assert orchestrated == [infra_id]

    deleted = {r["id"] for r in run.resources if r["status"] == "deleted"}
    assert f"{namespace}/services/lane-lb" in deleted and f"{namespace}/persistentvolumeclaims/lane-keep" in deleted
    assert f"{namespace}/serviceaccounts/launchpad-deployer" in deleted
    assert {"launchpad:sealed_credential", "launchpad:provider_identity", "launchpad:infrastructure"} <= {
        r["kind"] for r in run.resources if r["status"] == "deleted"}

    certificate = run.report["certificate"]
    manual = {r["kind"] for r in certificate["manual"]}
    expected = {"byo:namespace", "byo:retained-volumes"} | ({"byo:clusterrolebinding"} if discovery else set())
    assert manual == expected, certificate["manual"]
    assert certificate["simulated"] is False
    assert certificate["access_removed"] is False, "manual access items remain until the customer script reports"
    assert certificate["nothing_billable_left"] is False, "a Retain volume may still bill until the script runs"
    assert run.report["customer_context"] == {"namespace": namespace}
    assert not Infrastructure.objects.filter(id=infra_id).exists()

    with open(OUT, "w") as out:
        json.dump({"steps": run.steps, "certificate": certificate}, out, indent=1, default=str)
