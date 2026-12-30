"""Creating, editing and reading worker and cron apps through the service and the views, and the
rule that the catalog and the runner registry agree on which computes can run them."""
import uuid

import pytest
from rest_framework.test import force_authenticate
from shared.cloud_catalog import APP_KINDS, PROVIDERS, WEB

from api.services.application_service import ApplicationService

REPO = "https://github.com/o/r"


@pytest.fixture(autouse=True)
def jobs_on(settings):
    settings.BACKGROUND_JOBS_ENABLED = True


@pytest.fixture
def owner(schema_db):
    from api.models.user import User

    return User.objects.create(id=uuid.uuid4(), email=f"a-{uuid.uuid4()}@e.io", user_name="a")


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr(
        "api.services.infrastructure_permissions.InfrastructurePermissions.can_create_application",
        staticmethod(lambda *_a, **_k: True),
    )
    monkeypatch.setattr(
        "api.services.infrastructure_permissions.InfrastructurePermissions.can_update_application",
        staticmethod(lambda *_a, **_k: True),
    )
    monkeypatch.setattr("api.services.deployment_queue.DeploymentQueue.enqueue_deployment", lambda *a, **k: None)
    monkeypatch.setattr(
        "api.messaging.producer.producer.ApplicationEventProducer.publish_application_created",
        staticmethod(lambda *a, **k: None),
    )
    monkeypatch.setattr(
        "api.messaging.producer.producer.ApplicationEventProducer.publish_application_updated",
        staticmethod(lambda *a, **k: None),
    )


def _infra(owner, compute_type="ecs_fargate", provider="aws"):
    from api.models.infrastructure import Infrastructure

    return Infrastructure.objects.create(
        user=owner, name=f"i-{uuid.uuid4()}", cloud_provider=provider, code="123456789012", compute_type=compute_type,
    )


def _create(owner, infra, **extra):
    return ApplicationService().create_application(
        owner, {"infrastructure_id": str(infra.id), "name": "job", "project_remote_url": REPO, **extra},
    )


@pytest.mark.parametrize("compute_type", ["ecs_fargate", "eks", "ec2"])
def test_a_cron_app_stores_its_normalised_schedule_and_defaults(quiet, owner, compute_type):
    app = _create(owner, _infra(owner, compute_type), kind="cron", schedule="*/30 * * * *", start_command="python job.py")
    app.refresh_from_db()

    assert app.kind == "cron" and app.start_command == "python job.py"
    assert app.job_config == {
        "schedule": "0,30 * * * *", "timezone": "UTC", "concurrency_policy": "forbid",
        "timeout_seconds": 3600, "retries": 0,
    }


def test_a_worker_has_no_schedule_and_a_web_app_ignores_schedule_fields(quiet, owner):
    infra = _infra(owner)
    worker = _create(owner, infra, kind="worker", start_command="python run.py")
    web = _create(owner, infra, name="site", start_command="node server.js", schedule="* * * * *")

    assert (worker.kind, worker.job_config, worker.start_command) == ("worker", {}, "python run.py")
    assert (web.kind, web.job_config, web.start_command) == ("web", {}, "node server.js")


@pytest.mark.parametrize("extra,message", [
    ({"kind": "cron"}, "schedule is required"),
    ({"kind": "cron", "schedule": "61 * * * *"}, "out of range for the minute field"),
    ({"kind": "cron", "schedule": "0 3 1 * 1"}, "not both"),
    ({"kind": "cron", "schedule": "0 3 * * *", "timezone": "Mars/Base"}, "Unknown timezone"),
    ({"kind": "cron", "schedule": "0 3 * * *", "concurrency_policy": "allow"}, "concurrency_policy must be one of"),
    ({"kind": "cron", "schedule": "0 3 * * *", "timeout_seconds": 5}, "timeout_seconds must be between 60 and 86400"),
    ({"kind": "cron", "schedule": "0 3 * * *", "retries": 9}, "retries must be between 0 and 5"),
    ({"kind": "daemon"}, "kind must be one of"),
    ({"kind": "worker", "start_command": "x" * 300}, "Start command: Keep it under 255 characters"),
])
def test_invalid_job_settings_are_refused_with_the_reason(quiet, owner, extra, message):
    with pytest.raises(ValueError, match=message):
        _create(owner, _infra(owner), **extra)


def test_with_the_flag_off_only_web_apps_can_be_created(quiet, owner, settings):
    settings.BACKGROUND_JOBS_ENABLED = False

    with pytest.raises(ValueError, match="not enabled on this deployment"):
        _create(owner, _infra(owner), kind="worker")
    assert _create(owner, _infra(owner)).kind == "web"


@pytest.mark.parametrize("compute_type,provider", [("gke_autopilot", "gcp"), ("cloud_run", "gcp"), ("aks", "azure")])
def test_a_target_without_background_support_says_so(quiet, owner, compute_type, provider):
    with pytest.raises(ValueError, match="not available on this target yet"):
        _create(owner, _infra(owner, compute_type, provider), kind="cron", schedule="0 3 * * *")


def test_editing_a_cron_app_revalidates_and_keeps_the_other_settings(quiet, owner):
    app = _create(owner, _infra(owner), kind="cron", schedule="0 3 * * *", retries=2)

    updated = ApplicationService().update_application(owner.id, str(app.id), {"schedule": "15 4 * * 1", "timezone": "Asia/Kolkata"})

    assert updated.job_config["schedule"] == "15 4 * * 1" and updated.job_config["timezone"] == "Asia/Kolkata"
    assert updated.job_config["retries"] == 2
    with pytest.raises(ValueError, match="out of range"):
        ApplicationService().update_application(owner.id, str(app.id), {"schedule": "99 * * * *"})


def test_a_web_apps_schedule_cannot_be_edited_but_its_start_command_can(quiet, owner):
    app = _create(owner, _infra(owner))

    ApplicationService().update_application(owner.id, str(app.id), {"schedule": "0 3 * * *", "start_command": "x"})
    app.refresh_from_db()

    assert (app.start_command, app.job_config) == ("x", {})


@pytest.mark.django_db
def test_the_detail_view_shows_the_cron_summary_and_a_web_app_shows_none(quiet, owner, factory, orgs_off):
    from api.views.application import ApplicationDetailDeleteView

    infra = _infra(owner)
    cron_app = _create(owner, infra, kind="cron", schedule="0 3 * * *", timeout_seconds=900)
    web = _create(owner, infra, name="site")

    def detail(app):
        request = factory.get("/x/")
        force_authenticate(request, user=owner)
        return ApplicationDetailDeleteView.as_view()(request, pk=app.id).data

    shown = detail(cron_app)
    assert shown["kind"] == "cron" and shown["deployment_url"] is None
    assert shown["job"]["description"] == "every day at 03:00 UTC"
    assert shown["job"]["timeout_seconds"] == 900 and len(shown["job"]["next_runs"]) == 3
    assert set(shown["job"]["enforces"]) == {"timeout", "retries"}
    assert detail(web)["kind"] == "web" and detail(web)["job"] is None


@pytest.mark.django_db
def test_cron_preview(factory, owner):
    from api.views.job_runs import application_cron_preview

    def preview(**body):
        request = factory.post("/x/", body, format="json")
        force_authenticate(request, user=owner)
        return application_cron_preview(request).data

    good = preview(schedule="30 9 * * 1-5", timezone="America/New_York")
    assert good["valid"] and good["error"] is None
    assert good["description"] == "on Monday, Tuesday, Wednesday, Thursday, Friday at 09:30 America/New_York"
    assert len(good["next_runs"]) == 3 and good["next_runs"] == sorted(good["next_runs"])
    bad = preview(schedule="nope")
    assert bad["valid"] is False and "5 fields" in bad["error"] and bad["next_runs"] == []
    assert preview(schedule="0 3 * * *", timezone="Nowhere/Land")["valid"] is False


@pytest.mark.django_db
def test_run_history_says_so_when_the_target_does_not_record_it(quiet, owner, factory, orgs_off):
    from api.views.job_runs import application_runs

    app = _create(owner, _infra(owner), kind="cron", schedule="0 3 * * *")
    from api.models.application import Application

    Application.objects.filter(id=app.id).update(status="ACTIVE")
    request = factory.get("/x/", {"limit": "3"})
    force_authenticate(request, user=owner)

    response = application_runs(request, app_id=app.id)

    assert response.status_code == 200
    assert set(response.data) == {"supported", "runs", "note"}


def test_every_compute_that_offers_background_kinds_has_a_runner_and_the_reverse():
    from api.jobs.registry import JOB_RUNNERS

    offered = {c.id for p in PROVIDERS.values() for c in p.compute if set(c.app_kinds) - {WEB}}
    assert offered == set(JOB_RUNNERS)
    assert all(WEB in c.app_kinds and set(c.app_kinds) <= set(APP_KINDS) for p in PROVIDERS.values() for c in p.compute)


def test_pull_request_previews_cannot_be_switched_on_for_a_worker(quiet, owner, settings):
    settings.PREVIEW_DEPLOYMENTS_ENABLED = True
    app = _create(owner, _infra(owner), kind="worker")

    with pytest.raises(ValueError, match="only for web services"):
        ApplicationService().update_application(owner.id, str(app.id), {"preview_deployments": True})
