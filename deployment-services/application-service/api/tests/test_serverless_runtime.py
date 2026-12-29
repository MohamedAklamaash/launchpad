"""Real serverless-container runtime (Cloud Run, Container Apps), mock-verified: the broker in
infrastructure-service is faked. URLs come from the provider's response, and they have the same
shape as the demo simulation's (parity), so demo and real look alike in the dashboard."""
import re
import uuid

import pytest

from api.common.naming import image_ref
from api.runtimes import broker
from api.runtimes.azure import AzureDemoRuntime
from api.runtimes.gcp import GcpDemoRuntime
from api.runtimes.serverless import ServerlessRuntime

pytestmark = pytest.mark.django_db

SUBSCRIPTION = "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"
REAL = {
    "gcp": {
        "url": "https://shop-api-x7k2p9q4ma-uc.a.run.app",
        "service_ref": "projects/acme-prod-123/locations/us-central1/services/shop-api",
        "registry": "us-central1-docker.pkg.dev/acme-prod-123/lp-b02f4af344f8",
        "region": "us-central1", "compute": "cloud_run", "code": "acme-prod-123",
        "endpoint": "", "cluster": "projects/acme-prod-123/locations/us-central1",
    },
    "azure": {
        "url": "https://shop-api.happyhill-1a2b3c4d.westeurope.azurecontainerapps.io",
        "service_ref": f"/subscriptions/{SUBSCRIPTION}/resourceGroups/launchpad-acme/providers/Microsoft.App/containerApps/shop-api",
        "registry": "lpb02f4af344f8.azurecr.io",
        "region": "westeurope", "compute": "container_apps", "code": SUBSCRIPTION,
        "endpoint": "happyhill-1a2b3c4d.westeurope.azurecontainerapps.io",
        "cluster": f"/subscriptions/{SUBSCRIPTION}/resourceGroups/launchpad-acme/providers/Microsoft.App/managedEnvironments/lp-env",
    },
}


@pytest.fixture
def calls(monkeypatch):
    log = []

    def fake(infrastructure_id, operation, params):
        log.append((operation, params))
        provider = "azure" if params["image"].startswith("lp") else "gcp"
        return {"url": REAL[provider]["url"], "service_ref": REAL[provider]["service_ref"], "revision": "rev-1"}

    monkeypatch.setattr(broker, "run_operation", fake)
    return log


def _app(provider):
    from api.models.application import Application
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    spec = REAL[provider]
    owner = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=owner, name=f"i-{uuid.uuid4().hex[:6]}", cloud_provider=provider, compute_type=spec["compute"],
        max_cpu=4, max_memory=8, code=spec["code"], region=spec["region"], is_cloud_authenticated=True,
        organization_id=uuid.uuid4(),
    )
    Environment.objects.create(infrastructure=infra, status="ACTIVE", alb_dns=spec["endpoint"], vpc_id="net",
                               cluster_arn=spec["cluster"], ecr_repository_url=spec["registry"])
    return Application.objects.create(
        user=owner, infrastructure=infra, name="Shop API", project_remote_url="https://github.com/o/r",
        project_branch="main", project_commit_hash="b" * 40, port=8080, alloted_cpu=0.5, alloted_memory=1.0,
        status="CREATED", organization_id=infra.organization_id, envs={"NODE_ENV": "production"},
    )


def _service():
    from api.services.application_deployment_service import ApplicationDeploymentService

    return ApplicationDeploymentService()


def _built(runtime, monkeypatch, tag="shop-api-" + "b" * 40):
    def build(service, application, environment):
        record = {"image_tag": tag, "resolved_sha": "b" * 40, "image_digest": "sha256:" + "c" * 64,
                  "build_id": "build-1", "build_task_id": "task-1"}
        return image_ref(environment.ecr_repository_url, application.name, tag), record

    monkeypatch.setattr(runtime, "build_image", build)


@pytest.mark.parametrize("provider", ["gcp", "azure"])
def test_deploy_uses_the_providers_url_and_records_the_deployment(schema_db, monkeypatch, calls, provider):
    from api.models.deployment import Deployment

    runtime = ServerlessRuntime("X")
    _built(runtime, monkeypatch)
    app = _app(provider)
    url = runtime.deploy(_service(), app)

    assert url == REAL[provider]["url"]
    app.refresh_from_db()
    assert (app.status, app.deployment_url, app.service_arn) == ("ACTIVE", url, REAL[provider]["service_ref"])
    [(operation, params)] = calls
    assert operation == "deploy"
    assert params == {
        "service": "shop-api", "image": image_ref(REAL[provider]["registry"], app.name, "shop-api-" + "b" * 40),
        "port": 8080, "cpu": "0.5", "memory_mib": 1024, "max_instances": 3,
        "env": {"NODE_ENV": "production"}, "secret_env": {},
    }
    record = Deployment.objects.get(application=app)
    assert (record.status, record.triggered_by, record.build_id) == ("SUCCEEDED", "DEPLOY", "build-1")


def test_deploy_builds_through_the_platform_builder_like_ecs(schema_db, calls, monkeypatch):
    from types import SimpleNamespace

    from api.models.deployment import Deployment

    service, steps = _service(), []
    app = _app("azure")
    destination = image_ref(REAL["azure"]["registry"], app.name, "shop-api-" + "b" * 40)
    monkeypatch.setattr(service, "_enforce_build_budgets", lambda a: steps.append("budget"))
    monkeypatch.setattr(service, "_build_concurrency_key", lambda a: "slot-1")
    monkeypatch.setattr(service, "_release_build_concurrency_slot", lambda k: steps.append(f"release:{k}"))

    def start(application):
        steps.append("start")
        application.build_task_id = "task-9"
        return SimpleNamespace(build_id="build-9", destination=destination)

    monkeypatch.setattr(service, "_start_platform_build", start)
    monkeypatch.setattr(service, "_wait_for_platform_build", lambda a, h: steps.append("wait") or SimpleNamespace(
        resolved_sha="b" * 40, image_digest="sha256:" + "d" * 64))
    ServerlessRuntime("Azure").deploy(service, app)

    assert steps == ["budget", "start", "wait", "release:slot-1"]
    assert calls[0][1]["image"] == destination == f"{REAL['azure']['registry']}/shop-api:shop-api-" + "b" * 40
    record = Deployment.objects.get(application=app)
    assert (record.build_id, record.build_task_id, record.image_tag) == ("build-9", "task-9", "shop-api-" + "b" * 40)
    assert record.image_digest == "sha256:" + "d" * 64


def test_a_failed_build_never_reaches_the_provider(schema_db, calls, monkeypatch):
    from api.models.deployment import Deployment

    service, released = _service(), []
    monkeypatch.setattr(service, "_enforce_build_budgets", lambda a: None)
    monkeypatch.setattr(service, "_build_concurrency_key", lambda a: "slot-1")
    monkeypatch.setattr(service, "_release_build_concurrency_slot", released.append)

    def fail(_application):
        raise ValueError("registry_login returned a credential for a different registry")

    monkeypatch.setattr(service, "_start_platform_build", fail)
    app = _app("azure")
    with pytest.raises(ValueError):
        ServerlessRuntime("Azure").deploy(service, app)
    app.refresh_from_db()
    assert app.status == "FAILED" and "different registry" in app.error_message
    assert calls == [] and released == ["slot-1"]
    assert not Deployment.objects.filter(application=app).exists()


def test_broker_refusal_fails_the_deploy_and_records_it(schema_db, monkeypatch):
    from api.models.deployment import Deployment

    def refuse(*_a):
        raise broker.RuntimeBrokerError("Google Cloud onboarding stores no credential yet")

    monkeypatch.setattr(broker, "run_operation", refuse)
    runtime = ServerlessRuntime("Google Cloud")
    _built(runtime, monkeypatch)
    app = _app("gcp")
    with pytest.raises(broker.RuntimeBrokerError):
        runtime.deploy(_service(), app)
    app.refresh_from_db()
    assert app.status == "FAILED" and "stores no credential" in app.error_message
    assert Deployment.objects.get(application=app).status == "FAILED"


def test_rollback_redeploys_the_target_image_with_its_resources(schema_db, calls):
    app = _app("azure")
    target = type("Target", (), {"image_tag": "shop-api-" + "a" * 40, "cpu": 1.0, "memory": 2.0, "port": 3000})()
    url = ServerlessRuntime("Azure").rollback(_service(), app, target)
    assert url == REAL["azure"]["url"]
    [(operation, params)] = calls
    assert operation == "deploy"
    assert params["image"] == "lpb02f4af344f8.azurecr.io/shop-api:shop-api-" + "a" * 40
    assert (params["cpu"], params["memory_mib"], params["port"]) == ("1", 2048, 3000)
    app.refresh_from_db()
    assert (app.alloted_cpu, app.alloted_memory, app.port, app.status) == (1.0, 2.0, 3000, "ACTIVE")


def test_a_missing_url_is_an_error_not_a_fabrication(schema_db, monkeypatch):
    monkeypatch.setattr(broker, "run_operation", lambda *_a: {"service_ref": "x"})
    runtime = ServerlessRuntime("Azure")
    _built(runtime, monkeypatch)
    app = _app("azure")
    with pytest.raises(ValueError, match="reported no URL"):
        runtime.deploy(_service(), app)


@pytest.mark.parametrize("provider,demo", [("gcp", GcpDemoRuntime()), ("azure", AzureDemoRuntime())])
def test_real_urls_have_the_demo_simulations_shape(schema_db, provider, demo):
    app = _app(provider)
    app.name = "shop-api"
    environment = app.infrastructure.environments.first()
    simulated = demo.app_url(app, environment)
    slug_prefix = re.escape("https://shop-api")
    assert re.match(slug_prefix, simulated) and re.match(slug_prefix, REAL[provider]["url"])
    suffix = {"gcp": r"-[a-z0-9]+-[a-z]{2}\.a\.run\.app", "azure": r"\.[a-z0-9-]+\.westeurope\.azurecontainerapps\.io"}
    for url in (simulated, REAL[provider]["url"]):
        assert re.fullmatch(slug_prefix + suffix[provider], url), url


def test_broker_client_reports_refusals(monkeypatch):
    from shared.resilience import http_client

    class Response:
        status_code = 409

        def json(self):
            return {"error": "Azure has no serverless runtime for this infrastructure"}

    monkeypatch.setattr(http_client.ResilientHttpClient, "post", lambda self, *a, **k: Response())
    with pytest.raises(broker.RuntimeBrokerError, match="no serverless runtime"):
        broker.run_operation(uuid.uuid4(), "deploy", {})


def test_sleep_and_wake_go_through_the_broker(schema_db, calls, monkeypatch):
    log = []
    monkeypatch.setattr(broker, "run_operation", lambda infra_id, op, params: log.append((op, params)) or {})
    app = _app("gcp")
    runtime = ServerlessRuntime("Google Cloud")
    runtime.sleep(app)
    app.refresh_from_db()
    assert (app.status, app.is_sleeping) == ("SLEEPING", True)
    runtime.wake(app)
    app.refresh_from_db()
    assert (app.status, app.is_sleeping) == ("ACTIVE", False)
    assert log == [("sleep", {"service": "shop-api"}), ("wake", {"service": "shop-api"})]


def test_logs_come_back_oldest_first_in_the_services_result_type(schema_db, monkeypatch):
    monkeypatch.setattr(broker, "run_operation", lambda *_a: {"entries": [
        {"timestamp": "2026-12-10T00:00:02Z", "message": "listening"},
        {"timestamp": "2026-12-10T00:00:01Z", "message": "starting"},
    ]})
    result = ServerlessRuntime("Azure").logs(_app("azure"), container="app", minutes=15)
    assert [e["message"] for e in result.events] == ["starting", "listening"]
    assert (result.event_count, result.compute_type, result.truncated) == (2, "container_apps", False)


def test_metrics_report_requests_and_mark_the_rest_unavailable(schema_db, monkeypatch):
    from datetime import datetime, timezone

    seen = {}

    def fake(_infra_id, op, params):
        seen.update(params)
        return {"points": [{"timestamp": "2026-12-10T00:05:00Z", "value": "42"}]}

    monkeypatch.setattr(broker, "run_operation", fake)
    start = datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 10, 1, 0, tzinfo=timezone.utc)
    result = ServerlessRuntime("Google Cloud").metrics(_app("gcp"), time_range="1h", start=start, end=end, period=60)
    assert seen == {"service": "shop-api", "since": "2026-12-10T00:00:00Z", "until": "2026-12-10T01:00:00Z"}
    assert result.series["request_count"] == [{"t": "2026-12-10T00:05:00Z", "v": 42.0}]
    assert "request_count" not in result.unavailable and result.unavailable["cpu_percent"] == "not_reported_by_provider"


def test_domain_mapping_returns_what_the_provider_asks_for(schema_db, monkeypatch):
    seen = []

    def fake(_infra_id, op, params):
        seen.append((op, params))
        return {"records": [{"type": "CNAME", "name": "shop", "value": "ghs.googlehosted.com."}]}

    monkeypatch.setattr(broker, "run_operation", fake)
    result = ServerlessRuntime("Google Cloud").map_domain(_app("gcp"), "shop.example.com")
    assert seen == [("domain", {"service": "shop-api", "domain": "shop.example.com"})]
    assert result["records"][0]["value"] == "ghs.googlehosted.com."


@pytest.fixture
def real_mode(monkeypatch, settings):
    from api.runtimes import registry

    monkeypatch.setattr(registry, "is_dev_mode", lambda *_a: False)
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"gcp", "azure", "aws"})
    return settings


def _infra(provider, compute, is_mock=False):
    return type("Infra", (), {"cloud_provider": provider, "compute_type": compute, "is_mock": is_mock})()


@pytest.mark.parametrize("provider,compute,expected", [
    ("gcp", "cloud_run", "real"),
    ("azure", "container_apps", "real"),
    ("aws", "ecs_fargate", None),
    ("aws", "eks", None),
    ("gcp", "gke_autopilot", "kubernetes"),
    ("azure", "aks", "kubernetes"),
    ("aws", "ec2", "ec2"),
    ("gcp", "gce", "preview"),
])
def test_runtime_selection_matrix(real_mode, provider, compute, expected):
    from api.runtimes import registry

    app = type("App", (), {"infrastructure": _infra(provider, compute)})()
    if expected == "preview":
        with pytest.raises(registry.PreviewRuntimeUnavailable):
            registry.select_runtime(app)
    elif expected == "ec2":
        from api.runtimes.ec2 import Ec2DockerRuntime
        assert isinstance(registry.select_runtime(app), Ec2DockerRuntime)
    elif expected == "real":
        assert isinstance(registry.select_runtime(app), ServerlessRuntime)
    elif expected == "kubernetes":
        from api.runtimes.kubernetes import BrokeredKubernetesRuntime

        assert isinstance(registry.select_runtime(app), BrokeredKubernetesRuntime)
    else:
        assert registry.select_runtime(app) is None


def test_flag_off_keeps_the_beta_refusal(real_mode):
    from api.runtimes import registry

    real_mode.REAL_PROVISIONING_PROVIDERS = frozenset()
    with pytest.raises(registry.PreviewRuntimeUnavailable):
        registry.select_runtime(type("App", (), {"infrastructure": _infra("azure", "container_apps")})())


def test_demo_infrastructures_keep_the_demo_runtime_even_with_the_flag(monkeypatch, settings):
    from api.runtimes import registry

    monkeypatch.setattr(registry, "is_dev_mode", lambda *_a: True)
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"azure"})
    runtime = registry.select_runtime(type("App", (), {"infrastructure": _infra("azure", "container_apps", True)})())
    assert isinstance(runtime, AzureDemoRuntime)
    assert registry.real_runtime_for(_infra("azure", "container_apps", True)) is None


def test_dev_mode_never_selects_a_real_runtime_for_a_real_infrastructure(monkeypatch, settings):
    from api.runtimes import registry

    monkeypatch.setattr(registry, "is_dev_mode", lambda *_a: True)
    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"azure"})
    with pytest.raises(registry.PreviewRuntimeUnavailable):
        registry.select_runtime(type("App", (), {"infrastructure": _infra("azure", "container_apps")})())


def test_sleep_wake_logs_and_metrics_delegate_for_real_serverless_apps(schema_db, settings, monkeypatch):
    from api.services.app_metrics_service import AppMetricsService
    from api.services.application_sleep_service import ApplicationSleepService
    from api.services.runtime_logs_service import (
        RuntimeLogsService,
        UpstreamUnavailableError,
    )

    settings.REAL_PROVISIONING_PROVIDERS = frozenset({"azure"})
    ops = []

    def fake(_infra_id, op, params):
        ops.append(op)
        return {"entries": [], "points": []}

    monkeypatch.setattr(broker, "run_operation", fake)
    monkeypatch.setattr("api.services.application_sleep_service.create_boto3_session",
                        lambda *_a, **_k: pytest.fail("no AWS session for a serverless app"))
    monkeypatch.setattr("api.services.app_metrics_service._cache_get", lambda *_a: None)
    monkeypatch.setattr("api.services.app_metrics_service._cache_set", lambda *_a: None)
    app = _app("azure")
    app.status, app.service_arn = "ACTIVE", REAL["azure"]["service_ref"]
    app.save(update_fields=["status", "service_arn"])

    sleep = ApplicationSleepService()
    sleep.sleep_application(app)
    sleep.wake_application(app)
    owner = app.user_id
    monkeypatch.setattr("api.services.runtime_logs_service.get_owner_authorized_app", lambda *_a, **_k: app)
    monkeypatch.setattr("api.services.app_metrics_service.get_owner_authorized_app", lambda *_a, **_k: app)
    RuntimeLogsService().get_logs(user_id=owner, app_id=app.id, container="app", minutes=15, cursor=None, previous=False)
    AppMetricsService().get_metrics(user_id=owner, app_id=app.id, time_range="1h")
    assert ops == ["sleep", "wake", "logs", "metrics"]
    with pytest.raises(UpstreamUnavailableError, match="Live log streaming is not available"):
        RuntimeLogsService().open_stream(user_id=owner, app_id=app.id, container="app")
