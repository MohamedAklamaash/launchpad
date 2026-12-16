"""F10 demo: gcp and azure demo infrastructures provision through the same mock worker path
as AWS, with provider-shaped outputs and staged logs from their adapter; no AWS call, no
platform DNS/TLS (their URLs are the provider's own hosts); databases per provider engines."""
import re
import uuid
from unittest.mock import MagicMock, patch

import pytest
from api.services import terraform_worker as tw_mod
from api.services.terraform_worker import TerraformWorker

pytestmark = pytest.mark.django_db

AZURE_SUB = "6f1c2b9e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"


_CAPTURE = {}


@pytest.fixture(autouse=True)
def _dev(monkeypatch, django_capture_on_commit_callbacks):
    monkeypatch.setattr(tw_mod.time, "sleep", lambda *_a, **_k: None)
    monkeypatch.setattr(tw_mod, "is_dev_mode", lambda *_a, **_k: True)
    monkeypatch.setattr(tw_mod.threading, "Thread", MagicMock())
    _CAPTURE["on_commit"] = django_capture_on_commit_callbacks


def _infra(provider, compute, code, region, identity=None):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(
        user=user, name=f"i-{uuid.uuid4().hex[:6]}", cloud_provider=provider, compute_type=compute,
        max_cpu=4, max_memory=8, code=code, region=region, provider_identity=identity,
        organization_id=uuid.uuid4(), is_cloud_authenticated=True,
    )
    Infrastructure.objects.filter(id=infra.id).update(is_mock=True)
    infra.refresh_from_db()
    env = Environment.objects.create(infrastructure=infra, status="PENDING")
    return infra, env


def _provision(infra):
    producer = MagicMock()
    with patch.object(TerraformWorker, "_exec_tf", side_effect=AssertionError("no terraform in demo")), \
            patch("api.messaging.producer.producer.infra_producer", producer), \
            patch.object(tw_mod, "request_dns_reconcile") as dns, \
            patch.object(tw_mod, "ensure_certificate") as cert, \
            patch("api.cloud_providers.aws.authenticate.authenticate_infrastructure",
                  side_effect=AssertionError("no AWS auth for a non-AWS demo infra")), \
            _CAPTURE["on_commit"](execute=True):
        TerraformWorker.provision(str(infra.id))
    return producer, dns, cert


@pytest.mark.parametrize("compute,cluster,endpoint", [
    ("gke_autopilot", r"projects/acme-demo-1/locations/europe-west1/clusters/lp-[0-9a-f]{8}",
     r"34\.\d{1,3}\.\d{1,3}\.\d{1,3}"),
    ("cloud_run", r"projects/acme-demo-1/locations/europe-west1",
     r"lp-[0-9a-f]{8}-[0-9a-f]{10}-ew\.a\.run\.app"),
])
def test_gcp_demo_provisioning(compute, cluster, endpoint):
    infra, env = _infra("gcp", compute, "acme-demo-1", "europe-west1")
    _producer, dns, cert = _provision(infra)

    env.refresh_from_db()
    assert env.status == "ACTIVE"
    assert re.fullmatch(cluster, env.cluster_arn)
    assert re.fullmatch(endpoint, env.alb_dns)
    assert env.vpc_id == f"projects/acme-demo-1/global/networks/{env.cluster_arn.split('/')[-1] if compute == 'gke_autopilot' else env.vpc_id.split('/')[-1][:-4]}-vpc"
    assert env.ecr_repository_url.startswith("europe-west1-docker.pkg.dev/acme-demo-1/lp-")
    assert env.alb_arn is None and env.alb_security_group_id is None and env.ecs_task_execution_role_arn is None
    assert env.logs.startswith("[MOCK] demo mode: simulating Google Cloud in europe-west1")
    assert ("GKE Autopilot cluster" in env.logs) is (compute == "gke_autopilot")
    assert "Artifact Registry repository" in env.logs and "[MOCK] environment ACTIVE" in env.logs
    assert "amazonaws" not in env.logs + env.alb_dns + env.ecr_repository_url
    assert env.logs.endswith("\n[OUTPUT] parsed keys: network, cluster, endpoint, registry")
    dns.assert_not_called()
    cert.assert_not_called()


@pytest.mark.parametrize("compute,endpoint,cluster_part", [
    ("aks", r"lp-[0-9a-f]{8}\.centralindia\.cloudapp\.azure\.com", "Microsoft.ContainerService/managedClusters"),
    ("container_apps", r"lp-[0-9a-f]{8}-[0-9a-f]{8}\.centralindia\.azurecontainerapps\.io",
     "Microsoft.App/managedEnvironments"),
])
def test_azure_demo_provisioning_uses_the_customer_resource_group(compute, endpoint, cluster_part):
    infra, env = _infra("azure", compute, AZURE_SUB, "centralindia", {"resource_group": "launchpad-rg"})
    _provision(infra)

    env.refresh_from_db()
    assert env.status == "ACTIVE"
    assert re.fullmatch(endpoint, env.alb_dns)
    assert env.cluster_arn.startswith(f"/subscriptions/{AZURE_SUB}/resourceGroups/launchpad-rg/providers/")
    assert cluster_part in env.cluster_arn
    assert re.fullmatch(r"lp[0-9a-f]{12}\.azurecr\.io", env.ecr_repository_url)
    assert "creating resource group launchpad-rg in centralindia" in env.logs
    assert env.logs.endswith("\n[OUTPUT] parsed keys: network, cluster, endpoint, registry")


def test_names_are_deterministic_per_infrastructure_and_never_a_uuid_prefix():
    from api.cloud_providers.registry import adapter_for

    infra, _ = _infra("gcp", "cloud_run", "acme-demo-1", "us-central1")
    names = adapter_for("gcp").demo_names(infra, "us-central1", "cloud_run")
    assert names == adapter_for("gcp").demo_names(infra, "us-central1", "cloud_run")
    assert str(infra.id)[:8] not in names["name"]


def test_stages_are_written_progressively_before_active(monkeypatch):
    from api.models.environment import Environment

    infra, _env = _infra("gcp", "gke_autopilot", "acme-demo-1", "us-central1")
    seen = []
    original = TerraformWorker._play_mock_stages

    def spy(env_id, stages):
        original(env_id, stages)
        seen.append((Environment.objects.get(id=env_id).status, Environment.objects.get(id=env_id).logs))

    monkeypatch.setattr(TerraformWorker, "_play_mock_stages", staticmethod(spy))
    _provision(infra)
    status, logs = seen[0]
    assert status == "PROVISIONING"
    assert logs.count("\n") >= 4


def test_demo_database_outputs_are_provider_shaped():
    from api.models.database import Database

    infra, env = _infra("azure", "aks", AZURE_SUB, "eastus")
    env.status = "ACTIVE"
    env.save()
    db = Database.objects.create(name="orders", environment=env, engine="postgres", engine_version="16",
                                 instance_class="db.t4g.micro", allocated_storage=20, status="PENDING",
                                 organization_id=infra.organization_id)
    _provision(infra)

    db.refresh_from_db()
    assert db.status == "ACTIVE"
    assert re.fullmatch(r"lp-orders-[0-9a-f]{8}\.postgres\.database\.azure\.com", db.host)
    assert db.port == 5432
    assert db.secret_arn.startswith("https://lp") and ".vault.azure.net/secrets/launchpad-orders" in db.secret_arn
    env.refresh_from_db()
    assert "database orders (postgres) ready at" in env.logs
    mod = db.module_name()
    assert env.logs.endswith(f"{mod}.endpoint, {mod}.port, {mod}.secret")
    for aws_name in ("alb_", "ecr_", "ecs_", "cluster_arn", "vpc_id", "target_group", "secret_arn"):
        assert aws_name not in env.logs


def test_aws_demo_provisioning_is_unchanged():
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u")
    infra = Infrastructure.objects.create(user=user, name="aws-demo", cloud_provider="aws", max_cpu=4, max_memory=8,
                                          code="123456789012", metadata={"aws_region": "us-east-1"},
                                          organization_id=uuid.uuid4())
    Infrastructure.objects.filter(id=infra.id).update(is_mock=True)
    env = Environment.objects.create(infrastructure=infra, status="PENDING")
    with patch.object(TerraformWorker, "_exec_tf"), \
            patch("api.messaging.producer.producer.infra_producer"), \
            patch("api.cloud_providers.aws.authenticate.is_dev_mode", return_value=True), \
            patch.object(tw_mod, "ensure_certificate") as cert, \
            patch.object(tw_mod, "request_dns_reconcile") as dns, \
            _CAPTURE["on_commit"](execute=True):
        TerraformWorker.provision(str(infra.id))
    env.refresh_from_db()
    assert env.status == "ACTIVE"
    assert env.logs.startswith("[MOCK] synthesized environment outputs")
    assert env.alb_dns.endswith(".us-east-1.elb.amazonaws.com")
    assert (
        "\n[OUTPUT] parsed keys: alb_arn, alb_dns, alb_security_group_id, build_log_group, build_project, "
        "build_source_bucket, cluster_arn, ecr_repository_url,"
    ) in env.logs
    assert env.build_project.endswith("-build")
    assert env.build_log_group.startswith("/launchpad/build/")
    dns.assert_called_once()
    cert.assert_called_once()


@pytest.mark.parametrize("provider,compute,code,engine,ok", [
    ("gcp", "gke_autopilot", "acme-demo-1", "postgres", True),
    ("gcp", "cloud_run", "acme-demo-1", "docdb", False),
    ("azure", "container_apps", AZURE_SUB, "redis", True),
    ("aws", "eks", "123456789012", "postgres", False),
    ("aws", "ecs_fargate", "123456789012", "postgres", True),
])
def test_database_availability_is_decided_by_the_provider_adapter(provider, compute, code, engine, ok):
    from api.cloud_providers.registry import adapter_for
    from api.models.infrastructure import Infrastructure

    infra = Infrastructure(cloud_provider=provider, compute_type=compute, code=code)
    refusal = adapter_for(provider).database_refusal(infra, engine)
    assert (refusal is None) is ok


def test_destroy_of_a_preview_demo_infra_skips_platform_dns_and_completes():
    infra, env = _infra("gcp", "cloud_run", "acme-demo-1", "us-central1")
    _provision(infra)
    with patch.object(tw_mod, "request_and_await_dns_teardown") as teardown:
        TerraformWorker.destroy(str(infra.id))
    env.refresh_from_db()
    assert env.status == "DESTROYED"
    teardown.assert_not_called()


@pytest.fixture
def db_service(monkeypatch, settings):
    from api.services.database_service import DatabaseService

    settings.ORGS_ENABLED = False
    monkeypatch.setattr("api.services.database_service.InfraQueue", MagicMock())
    monkeypatch.setattr("api.services.database_service.precheck_database_create", lambda infra, engine: None)
    return DatabaseService()


def _active(provider, compute, code):
    infra, env = _infra(provider, compute, code, "us-central1" if provider == "gcp" else "eastus")
    env.status = "ACTIVE"
    env.save()
    return infra


@pytest.mark.parametrize("provider,compute,code,body", [
    ("gcp", "cloud_run", "acme-demo-1",
     {"engine": "postgres", "engine_version": "16", "instance_class": "db-g1-small", "allocated_storage": 20}),
    ("gcp", "gke_autopilot", "acme-demo-1", {"engine": "redis", "engine_version": "7.2", "instance_class": "BASIC_M1"}),
    ("azure", "aks", AZURE_SUB,
     {"engine": "mysql", "engine_version": "8.0.21", "instance_class": "B_Standard_B1ms", "allocated_storage": 32}),
])
def test_preview_providers_accept_their_own_database_tiers_on_any_compute(db_service, provider, compute, code, body):
    infra = _active(provider, compute, code)
    db = db_service.create_database(infra.user_id, infra.id, {"name": "appdb", **body})
    assert db.engine == body["engine"]
    assert db.instance_class == body["instance_class"]


@pytest.mark.parametrize("body,message", [
    ({"engine": "postgres", "engine_version": "16", "instance_class": "db.t3.micro", "allocated_storage": 20},
     "Unsupported instance_class"),
    ({"engine": "postgres", "engine_version": "17", "instance_class": "db-f1-micro", "allocated_storage": 20},
     "Unsupported engine_version"),
    ({"engine": "docdb", "engine_version": "5.0.0", "instance_class": "db.t3.medium", "allocated_storage": 20},
     "Google Cloud does not offer the docdb engine"),
])
def test_preview_providers_reject_aws_shaped_database_requests(db_service, body, message):
    infra = _active("gcp", "cloud_run", "acme-demo-1")
    with pytest.raises(ValueError, match=message):
        db_service.create_database(infra.user_id, infra.id, {"name": "appdb", **body})


def test_capabilities_list_database_options_per_provider(settings):
    from api.cloud_providers.registry import provider_capabilities

    settings.DEMO_MODE = True
    providers = {p["id"]: p for p in provider_capabilities()}
    gcp_pg = next(d for d in providers["gcp"]["databases"] if d["engine"] == "postgres")
    assert gcp_pg == {"engine": "postgres", "label": "Cloud SQL for PostgreSQL", "versions": ["16", "15"],
                      "instance_classes": ["db-f1-micro", "db-g1-small", "db-custom-1-3840"],
                      "usd_per_day": {"default": 0.25, "db-f1-micro": 0.25, "db-g1-small": 0.83, "db-custom-1-3840": 1.24}}
    aws_pg = next(d for d in providers["aws"]["databases"] if d["engine"] == "postgres")
    assert aws_pg["versions"] == list(settings.DATABASE_ENGINE_VERSIONS["postgres"])
    assert aws_pg["instance_classes"] == list(settings.DATABASE_INSTANCE_CLASSES["postgres"])
    azure_redis = next(d for d in providers["azure"]["databases"] if d["engine"] == "redis")
    assert azure_redis["versions"] == ["6"] and azure_redis["instance_classes"] == ["C0", "C1"]


def test_capabilities_keep_authored_option_order_so_the_default_is_the_smallest(settings):
    """The dashboard preselects the first version and instance class. Sorting them put
    db.r6g.large / cache.r6g.large / db-custom-1-3840 first, so switching engine in the
    create dialog defaulted to the largest class. Found by the mc-regress Floci run."""
    from api.cloud_providers.registry import provider_capabilities

    settings.DEMO_MODE = True
    first = {(p["id"], d["engine"]): (d["versions"][0], d["instance_classes"][0])
             for p in provider_capabilities() for d in p["databases"]}
    assert first[("aws", "postgres")] == ("17", "db.t3.micro")
    assert first[("aws", "mysql")] == ("8.4", "db.t3.micro")
    assert first[("aws", "redis")] == ("7.1", "cache.t3.micro")
    assert first[("aws", "docdb")] == ("5.0.0", "db.t3.medium")
    assert first[("gcp", "postgres")] == ("16", "db-f1-micro")
    assert first[("gcp", "redis")] == ("7.2", "BASIC_M1")
    assert first[("azure", "mysql")] == ("8.0.21", "B_Standard_B1ms")
    assert first[("azure", "redis")] == ("6", "C0")
