"""Workers and cron jobs end to end through the real deploy, sleep, wake and delete code, against the
mock AWS session and the mock Kubernetes API: what gets created, that sleep pauses every piece, and that
delete removes every piece by its exact name."""
import json
import uuid
from types import SimpleNamespace

import pytest

from api.jobs.names import cron_resource_name
from api.mock import mock_k8s
from api.mock.mock_session import MockClient, MockSession

ACCOUNT = "123456789012"
REGION = "us-east-1"
CLUSTER = f"arn:aws:ecs:{REGION}:{ACCOUNT}:cluster/infra-abc"
EKS_CLUSTER = f"arn:aws:eks:{REGION}:{ACCOUNT}:cluster/infra-abc"
REGISTRY = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/launchpad-abc"
EXEC_ROLE = f"arn:aws:iam::{ACCOUNT}:role/exec"
CRON_CONFIG = {
    "schedule": "0 3 * * *", "timezone": "UTC", "concurrency_policy": "forbid", "timeout_seconds": 600, "retries": 2,
}

RECORDED = ("register_task_definition", "create_service", "update_service", "create_schedule", "update_schedule",
            "create_schedule_group", "delete_schedule", "delete_schedule_group", "create_role", "put_role_policy",
            "delete_role_policy", "delete_role", "stop_task", "deregister_task_definition", "delete_log_group",
            "delete_service", "create_target_group", "create_rule")


@pytest.fixture(autouse=True)
def jobs_on(settings, platform_builder_mock_mode, monkeypatch):
    import time

    from api.k8s import deployer as deployer_mod

    settings.BACKGROUND_JOBS_ENABLED = True
    settings.EKS_HOST_MODE_ENABLED = False
    mock_k8s.reset()
    monkeypatch.setattr(deployer_mod, "app_config", SimpleNamespace(mode="dev"))
    monkeypatch.setattr(time, "sleep", lambda *_a, **_k: None)
    yield
    mock_k8s.reset()


@pytest.fixture
def demo_mode(monkeypatch):
    monkeypatch.setattr("api.common.envs.application.app_config", SimpleNamespace(mode="dev"))


@pytest.fixture
def calls(monkeypatch):
    log = []

    def wrap(name):
        original = getattr(MockClient, name)

        def recorder(self, **kwargs):
            log.append((self._service, name, kwargs))
            return original(self, **kwargs)

        monkeypatch.setattr(MockClient, name, recorder)

    for name in RECORDED:
        wrap(name)
    return log


def _named(log, operation):
    return [kwargs for _service, name, kwargs in log if name == operation]


def make_app(compute_type="ecs_fargate", kind="worker", **fields):
    from api.models.application import Application
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@example.com", user_name="t")
    infra = Infrastructure.objects.create(
        id=uuid.uuid4(), user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws", compute_type=compute_type,
        is_mock=True, code=ACCOUNT, is_cloud_authenticated=True, metadata={"aws_region": REGION},
    )
    Environment.objects.create(
        id=uuid.uuid4(), infrastructure=infra, status="ACTIVE", vpc_id="vpc-1", alb_security_group_id="sg-alb",
        cluster_arn=EKS_CLUSTER if compute_type == "eks" else CLUSTER, alb_dns="alb.example.com",
        alb_arn=f"arn:aws:elasticloadbalancing:{REGION}:{ACCOUNT}:loadbalancer/app/alb/1",
        ecr_repository_url=REGISTRY, ecs_task_execution_role_arn=EXEC_ROLE,
    )
    defaults = {
        "name": "nightly", "project_remote_url": "https://github.com/o/r", "project_branch": "main",
        "project_commit_hash": "abcdef0123456789", "port": 8080, "alloted_cpu": 0.25, "alloted_memory": 0.5,
        "envs": {"FOO": "bar"}, "start_command": "python worker.py --fast",
        "job_config": CRON_CONFIG if kind == "cron" else {},
    }
    return Application.objects.create(user=user, infrastructure=infra, kind=kind, **{**defaults, **fields})


def deploy(app, monkeypatch):
    from api.services.application_deployment_service import ApplicationDeploymentService

    session = MockSession(region=REGION, account_id=ACCOUNT, infra_id=str(app.infrastructure_id))
    service = ApplicationDeploymentService()
    monkeypatch.setattr(service, "_create_aws_session", lambda _infra: session)
    monkeypatch.setattr(
        "aws.session.create_boto3_session", lambda *_a, **_k: session,
    )
    monkeypatch.setattr(
        "api.services.application_cleanup_service.create_boto3_session", lambda *_a, **_k: session,
    )
    monkeypatch.setattr("api.k8s.targets.create_boto3_session", lambda *_a, **_k: session, raising=False)
    service.deploy_application(app)
    app.refresh_from_db()
    return session


def _sleep_service(session, monkeypatch):
    from api.services import application_deployment_service as svc
    from api.services.application_sleep_service import ApplicationSleepService

    monkeypatch.setattr(svc.ApplicationDeploymentService, "_create_aws_session", lambda self, _infra: session)
    monkeypatch.setattr("api.jobs.runners.ecs.EcsJobRunner._context", _context_with(session))
    return ApplicationSleepService()


def _context_with(session):
    from api.models import Environment
    from api.services.application_deployment_service import ApplicationDeploymentService

    def context(self, application):
        environment = Environment.objects.filter(infrastructure=application.infrastructure).first()
        return ApplicationDeploymentService(), session, environment

    return context


# ── ECS Fargate ──────────────────────────────────────────────────────────────────────────

@pytest.mark.django_db
def test_ecs_worker_is_a_service_with_no_load_balancer_and_no_port(monkeypatch, calls):
    app = make_app("ecs_fargate", "worker")
    deploy(app, monkeypatch)

    assert app.status == "ACTIVE" and app.deployment_url is None
    assert app.service_arn and app.task_definition_arn
    assert app.target_group_arn is None and app.listener_rule_arn is None
    [task] = _named(calls, "register_task_definition")
    [container] = task["containerDefinitions"]
    assert "portMappings" not in container and "healthCheck" not in container
    assert container["command"] == ["python", "worker.py", "--fast"]
    assert "PORT" not in {e["name"] for e in container["environment"]}
    [service] = _named(calls, "create_service")
    assert "loadBalancers" not in service and "healthCheckGracePeriodSeconds" not in service
    assert _named(calls, "create_target_group") == [] and _named(calls, "create_rule") == []
    from api.models.deployment import Deployment

    assert Deployment.objects.filter(application=app, status="SUCCEEDED").count() == 1


@pytest.mark.django_db
def test_ecs_cron_creates_one_schedule_group_and_role_under_one_exact_name(monkeypatch, calls):
    app = make_app("ecs_fargate", "cron")
    deploy(app, monkeypatch)

    name = cron_resource_name(app)
    assert app.status == "ACTIVE" and app.deployment_url is None and app.service_arn is None
    assert _named(calls, "create_service") == []
    [schedule] = _named(calls, "create_schedule")
    assert (schedule["Name"], schedule["GroupName"]) == (name, name)
    assert schedule["ScheduleExpression"] == "cron(0 3 * * ? *)"
    assert schedule["ScheduleExpressionTimezone"] == "UTC" and schedule["State"] == "ENABLED"
    assert schedule["Target"]["RetryPolicy"]["MaximumRetryAttempts"] == 2
    assert schedule["Target"]["Arn"] == CLUSTER
    assert schedule["Target"]["EcsParameters"]["TaskDefinitionArn"] == app.task_definition_arn
    assert schedule["Target"]["EcsParameters"]["NetworkConfiguration"]["awsvpcConfiguration"]["AssignPublicIp"] == "DISABLED"
    [group] = _named(calls, "create_schedule_group")
    assert group["Name"] == name
    [role] = _named(calls, "create_role")
    assert role["RoleName"] == name
    assert json.loads(role["AssumeRolePolicyDocument"])["Statement"][0]["Principal"] == {"Service": "scheduler.amazonaws.com"}
    [policy] = _named(calls, "put_role_policy")
    statements = json.loads(policy["PolicyDocument"])["Statement"]
    assert statements[0]["Action"] == "ecs:RunTask" and statements[0]["Resource"].endswith(f"task-definition/{app.task_family}:*")
    assert statements[1] == {
        "Effect": "Allow", "Action": "iam:PassRole", "Resource": EXEC_ROLE,
        "Condition": {"StringLike": {"iam:PassedToService": "ecs-tasks.amazonaws.com"}},
    }
    assert app.job_state["refs"]["schedule"] == name


@pytest.mark.django_db
def test_ecs_cron_sleep_disables_the_schedule_and_wake_enables_it(monkeypatch, calls):
    app = make_app("ecs_fargate", "cron")
    session = deploy(app, monkeypatch)
    sleeper = _sleep_service(session, monkeypatch)

    sleeper.sleep_application(app)
    app.refresh_from_db()
    assert app.status == "SLEEPING" and app.is_sleeping
    assert _named(calls, "update_schedule")[-1]["State"] == "DISABLED"

    sleeper.wake_application(app)
    app.refresh_from_db()
    assert app.status == "ACTIVE" and not app.is_sleeping
    assert _named(calls, "update_schedule")[-1]["State"] == "ENABLED"


@pytest.mark.django_db
def test_ecs_worker_sleep_scales_to_zero_and_wake_restores(monkeypatch, calls):
    app = make_app("ecs_fargate", "worker")
    session = deploy(app, monkeypatch)
    sleeper = _sleep_service(session, monkeypatch)

    sleeper.sleep_application(app)
    assert _named(calls, "update_service")[-1]["desiredCount"] == 0
    sleeper.wake_application(app)
    app.refresh_from_db()
    assert _named(calls, "update_service")[-1]["desiredCount"] == 1
    assert app.status == "ACTIVE"


@pytest.mark.django_db
def test_deleting_an_ecs_cron_app_removes_its_schedule_group_role_tasks_and_log_group(monkeypatch, calls):
    from api.services.application_cleanup_service import ApplicationCleanupService

    app = make_app("ecs_fargate", "cron")
    session = deploy(app, monkeypatch)
    calls.clear()

    ApplicationCleanupService().cleanup_application(app)

    name = cron_resource_name(app)
    assert _named(calls, "delete_schedule") == [{"Name": name, "GroupName": name}]
    assert _named(calls, "delete_schedule_group") == [{"Name": name}]
    assert _named(calls, "delete_role_policy") == [{"RoleName": name, "PolicyName": "run-task"}]
    assert _named(calls, "delete_role") == [{"RoleName": name}]
    assert [c["task"].rsplit("/", 1)[-1] for c in _named(calls, "stop_task")]
    assert {c["taskDefinition"] for c in _named(calls, "deregister_task_definition")} >= {app.task_definition_arn}
    assert _named(calls, "delete_log_group")[0]["logGroupName"] == app.log_group_name
    assert session is not None


@pytest.mark.django_db
def test_the_delete_request_hands_the_cron_refs_to_the_cleanup_job(monkeypatch, calls, no_side_effects):
    from api.models.application import Application
    from api.services.application_service import ApplicationService

    app = make_app("ecs_fargate", "cron")
    deploy(app, monkeypatch)
    monkeypatch.setattr("api.services.application_service.InfrastructurePermissions.can_delete_application",
                        staticmethod(lambda *_a, **_k: True))
    monkeypatch.setattr("api.services.application_service.orgs_enabled", lambda: False)
    monkeypatch.setattr("api.services.application_service.ApplicationEventProducer.publish_application_deleted",
                        staticmethod(lambda *_a, **_k: None))
    monkeypatch.setattr("api.services.custom_domain_routing.detach_custom_domains_for_application", lambda *_a: None)
    monkeypatch.setattr(
        "api.services.custom_domain_routing.notify_infrastructure_service_of_deleted_application", lambda *_a: None,
    )

    ApplicationService().delete_application(app.user_id, str(app.id))

    assert not Application.objects.filter(id=app.id).exists()
    queued = no_side_effects.enqueue_cleanup.call_args.kwargs
    assert queued["job_refs"]["schedule"] == cron_resource_name(app)


@pytest.mark.django_db
def test_the_cleanup_job_removes_cron_resources_even_though_the_row_is_gone(monkeypatch, calls):
    from api.jobs.cleanup import cleanup_job_resources

    app = make_app("ecs_fargate", "cron")
    session = deploy(app, monkeypatch)
    calls.clear()

    cleanup_job_resources(session, app.job_state["refs"])

    name = cron_resource_name(app)
    assert _named(calls, "delete_schedule") == [{"Name": name, "GroupName": name}]
    assert _named(calls, "delete_role") == [{"RoleName": name}]


@pytest.mark.django_db
def test_cron_run_history_comes_from_the_tasks_of_the_apps_family(monkeypatch, calls):
    from api.jobs.lifecycle import run_history

    app = make_app("ecs_fargate", "cron")
    session = deploy(app, monkeypatch)
    monkeypatch.setattr("api.jobs.runners.ecs.EcsJobRunner._context", _context_with(session))

    history = run_history(app, 10)

    assert history["supported"] is True and history["note"] is None
    assert history["runs"] and {r["status"] for r in history["runs"]} == {"succeeded"}
    assert history["runs"][0]["exit_code"] == 0 and history["runs"][0]["duration_seconds"] == 30


# ── Kubernetes (EKS) ─────────────────────────────────────────────────────────────────────

def _k8s_objects(app):
    return mock_k8s.get_mock_apis(str(app.infrastructure_id)).state.objects


@pytest.mark.django_db
def test_eks_worker_is_a_deployment_with_no_service_ingress_or_nginx(monkeypatch):
    app = make_app("eks", "worker")
    deploy(app, monkeypatch)

    kinds = {(kind, name) for kind, _ns, name in _k8s_objects(app)}
    assert ("deployment", "nightly") in kinds
    assert not {k for k, _ in kinds} & {"service", "ingress", "configmap", "cronjob"}
    pod = _k8s_objects(app)[("deployment", "app-nightly", "nightly")].spec.template.spec
    [container] = pod.containers
    assert container.name == "nightly-app" and container.args == ["python", "worker.py", "--fast"]
    assert container.ports is None
    assert pod.restart_policy == "Always" and pod.automount_service_account_token is False
    assert app.status == "ACTIVE" and app.deployment_url is None
    assert app.runtime_refs["deployment"] == "nightly" and "cronjob" not in app.runtime_refs


@pytest.mark.django_db
def test_eks_cron_is_a_cronjob_with_concurrency_deadline_and_retries(monkeypatch):
    app = make_app("eks", "cron")
    deploy(app, monkeypatch)

    cronjob = _k8s_objects(app)[("cronjob", "app-nightly", "nightly")]
    assert cronjob.spec.schedule == "0 3 * * *" and cronjob.spec.time_zone is None
    assert cronjob.spec.concurrency_policy == "Forbid"
    job = cronjob.spec.job_template.spec
    assert job.active_deadline_seconds == 600 and job.backoff_limit == 2
    assert job.template.spec.restart_policy == "Never"
    assert job.template.spec.containers[0].name == "nightly-app"
    assert ("deployment", "app-nightly", "nightly") not in _k8s_objects(app)
    assert app.runtime_refs["cronjob"] == "nightly"


@pytest.mark.django_db
def test_eks_cron_keeps_its_timezone_and_replace_policy(monkeypatch):
    app = make_app("eks", "cron")
    app.job_config = {**CRON_CONFIG, "timezone": "America/New_York", "concurrency_policy": "replace"}
    app.save()
    deploy(app, monkeypatch)

    spec = _k8s_objects(app)[("cronjob", "app-nightly", "nightly")].spec
    assert spec.time_zone == "America/New_York" and spec.concurrency_policy == "Replace"


@pytest.mark.django_db
def test_eks_redeploy_replaces_the_cronjob_by_deleting_and_creating(monkeypatch):
    app = make_app("eks", "cron")
    deploy(app, monkeypatch)
    first = _k8s_objects(app)[("cronjob", "app-nightly", "nightly")]
    app.job_config = {**CRON_CONFIG, "schedule": "30 4 * * *"}
    app.save()

    deploy(app, monkeypatch)

    second = _k8s_objects(app)[("cronjob", "app-nightly", "nightly")]
    assert second is not first and second.spec.schedule == "30 4 * * *"


@pytest.mark.django_db
def test_eks_cron_sleep_removes_the_cronjob_and_wake_applies_it_again(monkeypatch):
    from api.services.application_sleep_service import ApplicationSleepService

    app = make_app("eks", "cron")
    deploy(app, monkeypatch)

    ApplicationSleepService().sleep_application(app)
    app.refresh_from_db()
    assert app.status == "SLEEPING"
    assert ("cronjob", "app-nightly", "nightly") not in _k8s_objects(app)

    ApplicationSleepService().wake_application(app)
    app.refresh_from_db()
    assert app.status == "ACTIVE"
    assert _k8s_objects(app)[("cronjob", "app-nightly", "nightly")].spec.schedule == "0 3 * * *"


@pytest.mark.django_db
def test_eks_worker_sleep_scales_to_zero_and_wake_restores_the_replicas(monkeypatch):
    from api.services.application_sleep_service import ApplicationSleepService

    app = make_app("eks", "worker")
    deploy(app, monkeypatch)

    ApplicationSleepService().sleep_application(app)
    assert _k8s_objects(app)[("deployment", "app-nightly", "nightly")] == {"spec": {"replicas": 0}}
    ApplicationSleepService().wake_application(app)
    app.refresh_from_db()
    assert _k8s_objects(app)[("deployment", "app-nightly", "nightly")] == {"spec": {"replicas": 1}}
    assert app.status == "ACTIVE" and not app.is_sleeping


@pytest.mark.django_db
@pytest.mark.parametrize("kind,object_kind", [("worker", "deployment"), ("cron", "cronjob")])
def test_deleting_a_kubernetes_job_app_removes_its_workload_and_namespace(monkeypatch, kind, object_kind):
    from api.services.application_cleanup_service import ApplicationCleanupService

    app = make_app("eks", kind)
    deploy(app, monkeypatch)
    assert any(k == object_kind for k, _ns, _n in _k8s_objects(app))

    ApplicationCleanupService().cleanup_application(app)

    assert not any(k in (object_kind, "namespace") for k, _ns, _n in _k8s_objects(app))


# ── Demo and unsupported targets ─────────────────────────────────────────────────────────

@pytest.mark.django_db
def test_a_demo_target_deploys_a_job_app_without_a_cloud(monkeypatch, demo_mode):
    from api.models.environment import Environment

    app = make_app("byo_k8s", "cron")
    app.infrastructure.cloud_provider = "byo"
    app.infrastructure.save()
    Environment.objects.filter(infrastructure=app.infrastructure).update(alb_dns="10.0.0.1")
    from api.services.application_deployment_service import ApplicationDeploymentService

    ApplicationDeploymentService().deploy_application(app)
    app.refresh_from_db()

    assert app.status == "ACTIVE" and app.deployment_url is None
    assert app.job_state["simulated"] is True


@pytest.mark.django_db
def test_a_target_without_a_runner_fails_the_deploy_honestly(monkeypatch, demo_mode):
    from api.services.application_deployment_service import ApplicationDeploymentService

    app = make_app("cloud_run", "worker")
    app.infrastructure.cloud_provider = "gcp"
    app.infrastructure.save()

    with pytest.raises(ValueError, match="not available on this target yet"):
        ApplicationDeploymentService().deploy_application(app)
    app.refresh_from_db()
    assert app.status == "FAILED" and "not available on this target yet" in app.error_message


@pytest.mark.django_db
def test_with_the_flag_off_a_deploy_of_an_existing_job_app_is_refused(monkeypatch, settings):
    from api.services.application_deployment_service import ApplicationDeploymentService

    settings.BACKGROUND_JOBS_ENABLED = False
    app = make_app("ecs_fargate", "worker")

    with pytest.raises(ValueError, match="not enabled on this deployment"):
        ApplicationDeploymentService().deploy_application(app)
    app.refresh_from_db()
    assert app.status == "FAILED"


@pytest.mark.django_db
def test_with_the_flag_off_a_web_apps_task_definition_is_unchanged(settings, monkeypatch, calls):
    from api.models import Environment
    from api.services.application_deployment_service import ApplicationDeploymentService

    settings.BACKGROUND_JOBS_ENABLED = False
    app = make_app("ecs_fargate", "web", start_command=None)
    session = MockSession(region=REGION, account_id=ACCOUNT, infra_id=str(app.infrastructure_id))

    ApplicationDeploymentService()._create_task_definition(
        session, app, Environment.objects.get(infrastructure=app.infrastructure), resolved_sha="a" * 40,
    )

    [task] = _named(calls, "register_task_definition")
    app_container, nginx = task["containerDefinitions"]
    assert app_container["portMappings"][0]["containerPort"] == 8080 and "healthCheck" in app_container
    assert "command" not in app_container and nginx["name"].endswith("-nginx")
    assert "PORT" in {e["name"] for e in app_container["environment"]}


# ── Rollback ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.django_db
def test_rolling_back_a_cron_app_applies_the_earlier_image_to_the_schedule(monkeypatch, calls):
    from api.models.deployment import Deployment
    from api.services.application_deployment_service import ApplicationDeploymentService

    app = make_app("eks", "cron")
    deploy(app, monkeypatch)
    first = Deployment.objects.filter(application=app).first()
    session = MockSession(region=REGION, account_id=ACCOUNT, infra_id=str(app.infrastructure_id))
    service = ApplicationDeploymentService()
    monkeypatch.setattr(service, "_create_aws_session", lambda _infra: session)

    service.rollback_application(app, first)

    cronjob = _k8s_objects(app)[("cronjob", "app-nightly", "nightly")]
    image = cronjob.spec.job_template.spec.template.spec.containers[0].image
    assert image.endswith(first.image_digest) if first.image_digest else image.endswith(first.image_tag)
    assert Deployment.objects.filter(application=app, triggered_by="ROLLBACK", status="SUCCEEDED").count() == 1


# ── Metrics on apps without a load balancer ──────────────────────────────────────────────

def _metrics(app, monkeypatch):
    from datetime import datetime, timezone

    from api.models import Environment
    from api.services.app_metrics_service import AppMetricsService

    queried = []
    service = AppMetricsService()
    monkeypatch.setattr(service, "_run_queries", lambda _cw, queries, *_a: queried.extend(queries) or {})
    session = MockSession(region=REGION, account_id=ACCOUNT, infra_id=str(app.infrastructure_id))
    now = datetime.now(timezone.utc)
    result = service._ecs_metrics(
        session, app, Environment.objects.get(infrastructure=app.infrastructure), app.infrastructure,
        "1h", 60, now, now, 1e12,
    )
    return result, queried


@pytest.mark.django_db
def test_an_ecs_worker_reports_cpu_and_memory_and_no_load_balancer_series(monkeypatch):
    service_arn = f"arn:aws:ecs:{REGION}:{ACCOUNT}:service/infra-abc/nightly-service"
    app = make_app("ecs_fargate", "worker", service_arn=service_arn)

    result, queried = _metrics(app, monkeypatch)

    assert {q["Id"] for q in queried} == {"cpu_percent", "memory_percent"}
    assert set(result.unavailable.values()) == {"no_load_balancer"}


@pytest.mark.django_db
def test_an_ecs_cron_app_has_no_always_on_series_and_makes_no_cloud_call(monkeypatch):
    app = make_app("ecs_fargate", "cron")

    result, queried = _metrics(app, monkeypatch)

    assert queried == []
    assert set(result.unavailable.values()) == {"scheduled_job"} and "cpu_percent" in result.unavailable
