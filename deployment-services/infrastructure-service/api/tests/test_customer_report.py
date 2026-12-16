"""Customer-run verifier report: the owner mints a run-scoped token after a completed run whose
leftovers only the customer can remove; the provider's removal script posts its --verify report
with it; the certificate is updated. Wrong, rotated or expired tokens are rejected."""
import uuid
from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate


@pytest.fixture
def completed_byo_run(db, monkeypatch):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User
    from api.services.nuke_worker import NukeWorker

    monkeypatch.setattr("api.services.nuke_service.InfraQueue", MagicMock())
    monkeypatch.setattr("api.services.nuke_worker.NotificationService", MagicMock())
    monkeypatch.setattr("api.services.notification.NotificationService.send_destroy_success", MagicMock())
    monkeypatch.setattr("api.services.nuke_worker._nuke_applications", lambda infra_id: {"errors": []})
    owner = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.com", user_name="t", role="super_admin")
    infra = Infrastructure.objects.create(
        user=owner, name="kind", cloud_provider="byo", max_cpu=1, max_memory=1, code="cluster-1", is_mock=True,
        provider_identity={"namespace": "apps"},
    )
    Environment.objects.create(infrastructure=infra, status="ACTIVE")
    _post(owner, f"/api/v1/infrastructures/{infra.id}/nuke/", {"confirm_name": "kind"}, infra.id)
    NukeWorker.run(str(infra.id))
    return owner, infra.id


def _post(user, path, data, infra_id=None, headers=None):
    from api.views.nuke import (
        infrastructure_nuke,
        infrastructure_nuke_customer_report,
        infrastructure_nuke_report_token,
    )

    request = APIRequestFactory().post(path, data, format="json", **(headers or {}))
    if path.endswith("customer-report/"):
        return infrastructure_nuke_customer_report(request)
    force_authenticate(request, user=user)
    view = infrastructure_nuke_report_token if path.endswith("report-token/") else infrastructure_nuke
    return view(request, infra_id=str(infra_id))


def _token(resp):
    return resp.data["command"].split("LAUNCHPAD_REPORT_TOKEN=")[1].split()[0]


def _report(ok=True):
    leftovers = [] if ok else [{"kind": "k8s:namespace", "id": "apps", "status": "manual", "billable": False}]
    return {"leftovers": leftovers, "checked_scopes": ["namespace/apps"], "unchecked_scopes": [], "checker": "customer_script",
            "provider": "byo", "infra_id": "ignored"}


def test_the_byo_command_carries_the_namespace_captured_before_purge(completed_byo_run):
    owner, infra_id = completed_byo_run
    resp = _post(owner, f"/api/v1/infrastructures/{infra_id}/nuke/report-token/", {"origin": "https://lp.example.com"}, infra_id)
    assert resp.status_code == 200, resp.data
    command = resp.data["command"]
    assert f"LAUNCHPAD_INFRA_ID={infra_id}" in command
    assert "LAUNCHPAD_NAMESPACE=apps" in command
    assert command.endswith("--report-to https://lp.example.com/api/infrastructures/nuke/customer-report")


def test_an_ok_customer_report_completes_the_certificate(completed_byo_run):
    from api.models.nuke_run import NukeRun

    owner, infra_id = completed_byo_run
    token = _token(_post(owner, f"/api/v1/infrastructures/{infra_id}/nuke/report-token/", {"origin": "https://lp.example.com"}, infra_id))
    resp = _post(None, "/api/v1/infrastructures/nuke/customer-report/", {"infra_id": str(infra_id), "report": _report()},
                 headers={"HTTP_X_LAUNCHPAD_REPORT_TOKEN": token})
    assert resp.status_code == 200, resp.data
    certificate = NukeRun.objects.get(infrastructure_id=infra_id).report["certificate"]
    assert certificate["access_removed"] and certificate["nothing_billable_left"]
    assert certificate["customer_verify"]["checker"] == "customer_script"


def test_a_failing_customer_report_is_stored_without_clearing_the_manual_items(completed_byo_run):
    from api.models.nuke_run import NukeRun

    owner, infra_id = completed_byo_run
    token = _token(_post(owner, f"/api/v1/infrastructures/{infra_id}/nuke/report-token/", {"origin": "https://lp.example.com"}, infra_id))
    _post(None, "/api/v1/infrastructures/nuke/customer-report/", {"infra_id": str(infra_id), "report": _report(ok=False)},
          headers={"HTTP_X_LAUNCHPAD_REPORT_TOKEN": token})
    certificate = NukeRun.objects.get(infrastructure_id=infra_id).report["certificate"]
    assert certificate["customer_verify"]["ok"] is False


def test_a_wrong_or_expired_token_is_rejected(completed_byo_run):
    from api.models.nuke_run import NukeRun

    owner, infra_id = completed_byo_run
    url = "/api/v1/infrastructures/nuke/customer-report/"
    body = {"infra_id": str(infra_id), "report": _report()}
    assert _post(None, url, body, headers={"HTTP_X_LAUNCHPAD_REPORT_TOKEN": "nope"}).status_code == 401
    assert _post(None, url, body).status_code == 400

    first = _token(_post(owner, f"/api/v1/infrastructures/{infra_id}/nuke/report-token/", {"origin": "https://lp.example.com"}, infra_id))
    second = _token(_post(owner, f"/api/v1/infrastructures/{infra_id}/nuke/report-token/", {"origin": "https://lp.example.com"}, infra_id))
    assert _post(None, url, body, headers={"HTTP_X_LAUNCHPAD_REPORT_TOKEN": first}).status_code == 401

    NukeRun.objects.filter(infrastructure_id=infra_id).update(report_token_expires_at=timezone.now() - timedelta(seconds=1))
    assert _post(None, url, body, headers={"HTTP_X_LAUNCHPAD_REPORT_TOKEN": second}).status_code == 401


def test_no_command_without_a_public_origin(completed_byo_run, monkeypatch):
    owner, infra_id = completed_byo_run
    monkeypatch.delenv("LAUNCHPAD_OIDC_ISSUER", raising=False)
    resp = _post(owner, f"/api/v1/infrastructures/{infra_id}/nuke/report-token/", {"origin": "http://evil.example"}, infra_id)
    assert resp.status_code == 409
