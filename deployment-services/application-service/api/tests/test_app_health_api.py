"""The health and alert fields on the application list and detail responses, the alerts toggle on
PATCH, and EC2 (Docker host) metrics: CloudWatch AWS/EC2 series, with memory reported unavailable."""
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from api.runtimes.ec2 import Ec2DockerRuntime
from api.services import app_metrics_service as metrics_mod
from api.services.app_metrics_service import AppMetricsService


@pytest.fixture
def make_app(schema_db):
    from api.models.application import Application
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    def _make(status="ACTIVE", compute_type="ecs_fargate", is_mock=True, **overrides):
        user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.com", user_name="t")
        infra = Infrastructure.objects.create(
            user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws", compute_type=compute_type,
            is_mock=is_mock, code="123456789012", is_cloud_authenticated=True,
        )
        app = Application.objects.create(
            user=user, infrastructure=infra, name="web", project_remote_url="https://github.com/o/r",
            project_branch="main", project_commit_hash="a" * 40, port=8080, status=status, **overrides,
        )
        return app, user

    return _make


def _req(user_id):
    return SimpleNamespace(user=SimpleNamespace(id=user_id))


@pytest.mark.django_db
def test_detail_carries_health_and_alert_setting(make_app, orgs_off):
    from api.views.application import ApplicationDetailDeleteView

    app, user = make_app("ACTIVE", health_state="degraded")
    data = ApplicationDetailDeleteView().get(_req(user.id), pk=str(app.id)).data
    assert data["health_state"] == "degraded" and data["alerts_enabled"] is True
    assert data["health_reason"]


@pytest.mark.django_db
@pytest.mark.parametrize("status,sleeping,expected", [
    ("ACTIVE", False, "healthy"), ("ACTIVE", True, "sleeping"), ("DEPLOYING", False, "deploying"),
    ("FAILED", False, "unhealthy"), ("CREATED", False, "not_deployed"),
])
def test_list_derives_health_from_status_without_calling_the_cloud(make_app, orgs_off, status, sleeping, expected):
    from api.views.application import ApplicationListCreateView

    app, user = make_app(status, is_sleeping=sleeping)
    request = SimpleNamespace(user=SimpleNamespace(id=user.id), query_params={"infrastructure_id": str(app.infrastructure_id)})
    rows = ApplicationListCreateView().get(request).data
    assert [r["health_state"] for r in rows] == [expected]
    assert rows[0]["alerts_enabled"] is True


@pytest.mark.django_db
def test_alerts_can_be_switched_off_and_on_through_update(make_app, orgs_off, no_side_effects):
    from api.services.application_service import ApplicationService

    app, user = make_app("ACTIVE")
    service = ApplicationService()
    service.update_application(user.id, app.id, {"alerts_enabled": False}, actor=user)
    app.refresh_from_db()
    assert app.alerts_enabled is False
    service.update_application(user.id, app.id, {"alerts_enabled": True}, actor=user)
    app.refresh_from_db()
    assert app.alerts_enabled is True


@pytest.mark.django_db
def test_alerts_enabled_must_be_a_boolean(make_app, orgs_off, no_side_effects):
    from api.services.application_service import ApplicationService

    app, user = make_app("ACTIVE")
    with pytest.raises(ValueError, match="alerts_enabled"):
        ApplicationService().update_application(user.id, app.id, {"alerts_enabled": "no"}, actor=user)


class _FakeCloudWatch:
    def __init__(self, results):
        self.calls = []
        self._results = results

    def get_metric_data(self, **kwargs):
        self.calls.append(kwargs)
        return {"MetricDataResults": self._results}


def _stamps(count=3):
    end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    return [end - timedelta(minutes=count - i) for i in range(count)]


@pytest.fixture
def ec2_app(make_app, monkeypatch):
    app, _ = make_app("ACTIVE", compute_type="ec2", is_mock=False)
    cloudwatch = _FakeCloudWatch([
        {"Id": "cpu_percent", "Timestamps": _stamps(), "Values": [10.0, 20.0, 30.5]},
        {"Id": "network_in_bytes", "Timestamps": _stamps(), "Values": [100.0, 200.0, 300.0]},
        {"Id": "network_out_bytes", "Timestamps": [], "Values": []},
    ])
    session = SimpleNamespace(client=lambda name, config=None: cloudwatch)
    monkeypatch.setattr(Ec2DockerRuntime, "_session", lambda self, infra: session)
    monkeypatch.setattr(Ec2DockerRuntime, "_instance_id", lambda self, application: "i-0abc")
    monkeypatch.setattr(metrics_mod, "_cache_get", lambda *a: None)
    monkeypatch.setattr(metrics_mod, "_cache_set", lambda *a: None)
    return app, cloudwatch


@pytest.mark.django_db
def test_ec2_metrics_read_cpu_and_network_for_the_instance(ec2_app, settings):
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    app, cloudwatch = ec2_app
    result = AppMetricsService().fetch_metrics(app, "1h")

    queries = {q["Id"]: q["MetricStat"] for q in cloudwatch.calls[0]["MetricDataQueries"]}
    assert set(queries) == {"cpu_percent", "network_in_bytes", "network_out_bytes"}
    assert queries["cpu_percent"]["Metric"] == {
        "Namespace": "AWS/EC2", "MetricName": "CPUUtilization",
        "Dimensions": [{"Name": "InstanceId", "Value": "i-0abc"}],
    }
    assert queries["network_in_bytes"]["Stat"] == "Sum"
    assert [p["v"] for p in result.series["cpu_percent"]] == [10.0, 20.0, 30.5]
    assert result.series["network_out_bytes"] == []


@pytest.mark.django_db
def test_ec2_memory_and_load_balancer_series_are_unavailable_not_invented(ec2_app, settings):
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    app, _ = ec2_app
    result = AppMetricsService().fetch_metrics(app, "1h")

    assert result.unavailable["memory_percent"] == "needs_cloudwatch_agent"
    assert result.unavailable["request_count"] == "no_load_balancer"
    assert result.unavailable["healthy_targets"] == "no_load_balancer"
    assert "cpu_percent" not in result.unavailable
    assert result.series["memory_percent"] == [] and result.series["request_count"] == []


@pytest.mark.django_db
def test_simulated_ec2_reports_cpu_and_network_but_never_memory(make_app, monkeypatch):
    import aws.session as aws_session_mod

    dev = SimpleNamespace(mode="dev")
    monkeypatch.setattr(aws_session_mod, "app_config", dev)
    monkeypatch.setattr(metrics_mod, "app_config", dev)
    app, _ = make_app("ACTIVE", compute_type="ec2", is_mock=True)
    monkeypatch.setattr(metrics_mod, "_cache_get", lambda *a: None)
    monkeypatch.setattr(metrics_mod, "_cache_set", lambda *a: None)
    from api.models.environment import Environment

    Environment.objects.create(
        infrastructure=app.infrastructure, status="ACTIVE", vpc_id="v", cluster_arn="arn:aws:ecs:r:1:cluster/c",
    )
    app.service_arn = "arn:aws:ecs:r:1:service/c/s"
    app.save(update_fields=["service_arn"])
    result = AppMetricsService().fetch_metrics(app, "1h")

    assert result.series["cpu_percent"] and result.series["network_in_bytes"]
    assert result.series["memory_percent"] == []
    assert result.unavailable["memory_percent"] == "needs_cloudwatch_agent"
