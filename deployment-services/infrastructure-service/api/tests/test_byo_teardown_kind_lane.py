"""Real-cluster lane: bring-your-own teardown with only the scripted namespace-scoped token.

Skipped unless deploy/k8s-kind/run-kind-lane.sh set LAUNCHPAD_BYO_TEARDOWN_LANE after seeding the
namespace with a Deployment, a LoadBalancer Service (MetalLB), and claims on a Delete and a Retain
StorageClass. ByoTeardown runs through the real DirectClusterOps (pinned address, verified TLS):
inventory changes nothing, destroy empties the namespace (load balancers first), verify is clean,
revoking deletes the ServiceAccount, and the cluster then rejects the token with 401. What the
token cannot do (the namespace, the Retain volume) comes back as manual steps; the lane runs the
customer script for those.
"""
import json
import os
import time

import pytest
from api.tests.test_byo_kind_lane import _onboarded, lane  # noqa: F401

LANE = os.environ.get("LAUNCHPAD_BYO_TEARDOWN_LANE", "")
OUT = os.environ.get("LAUNCHPAD_BYO_TEARDOWN_OUT", "")

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(not (LANE and OUT and os.environ.get("LAUNCHPAD_BYO_CALLBACK")),
                       reason="needs the kind lane (deploy/k8s-kind/run-kind-lane.sh)"),
]


def _until(fn, seconds):
    from api.cloud_providers.teardown import Retryable

    deadline = time.monotonic() + seconds
    while True:
        try:
            return fn()
        except Retryable:
            if time.monotonic() > deadline:
                raise
            time.sleep(3)


@pytest.mark.usefixtures("lane")
def test_teardown_empties_the_namespace_and_revokes_access():
    from api.cloud_providers.registry import adapter_for
    from api.cloud_providers.teardown import TeardownContext

    infra, payload = _onboarded()
    namespace = payload["identity"]["namespace"]
    port = adapter_for("byo").teardown(infra)
    emitted = []
    ctx = TeardownContext(infra=infra, emit=emitted.append)

    inventory = {r.id: r for r in port.inventory(ctx)}
    assert inventory == {r.id: r for r in port.inventory(ctx)}, "inventory must not change anything"
    lb = inventory[f"{namespace}/services/lane-lb"]
    assert lb.billable and lb.usd_per_day
    for claim in ("lane-data", "lane-keep"):
        assert inventory[f"{namespace}/persistentvolumeclaims/{claim}"].billable
    assert f"{namespace}/deployments/lane-app" in inventory

    destroyed = _until(lambda: port.destroy(ctx), 240)
    report = port.verify(ctx)
    assert report.ok, report.to_dict()
    assert any(r.id == f"{namespace}/services/lane-lb" and r.status == "deleted" for r in emitted)

    [revoked] = port.revoke_access(ctx)
    assert revoked.status == "deleted"
    revoked_report = _until(lambda: port.verify_access_revoked(ctx), 60)
    expected = {"byo:namespace", "byo:retained-volumes"}
    if adapter_for("byo").discovery_scope(infra) == "cluster":
        # The lane onboards with --discovery: the cluster-scoped ClusterRoleBinding outlives the
        # ServiceAccount and is a manual (free) step for the customer script.
        expected.add("byo:clusterrolebinding")
    assert {r.kind for r in revoked_report.leftovers} == expected
    assert port.revoke_access(ctx)[0].status == "deleted", "a resumed revoke is a no-op"

    with open(OUT, "w") as out:
        json.dump({"inventory": sorted(inventory), "destroyed": [r.id for r in destroyed],
                   "verify": report.to_dict(), "revoked": revoked_report.to_dict()}, out, indent=1)
