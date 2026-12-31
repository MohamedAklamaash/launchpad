import uuid

import pytest

from api.mock import mock_k8s
from api.mock.mock_session import MockSession

ACCOUNT_ID = "000000000000"
CLUSTER_ARN = f"arn:aws:eks:us-west-2:{ACCOUNT_ID}:cluster/infra-abc123"


@pytest.fixture(autouse=True)
def _eks_host_mode_flag(settings):
    settings.EKS_HOST_MODE_ENABLED = True


@pytest.fixture(autouse=True)
def clean_mock_k8s():
    mock_k8s.reset()
    yield
    mock_k8s.reset()


@pytest.fixture(autouse=True)
def dev_mode(monkeypatch):
    from types import SimpleNamespace

    from api.k8s import deployer as deployer_mod
    monkeypatch.setattr(deployer_mod, "app_config", SimpleNamespace(mode="dev"))


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    import time as _time

    monkeypatch.setattr(_time, "sleep", lambda *_a, **_k: None)


@pytest.fixture
def application(schema_db):
    from api.models.application import Application
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.com", user_name="t")
    infra = Infrastructure.objects.create(
        user=user, name="infra-x", cloud_provider="aws", compute_type="eks",
        is_mock=True, code=ACCOUNT_ID,
        is_cloud_authenticated=True, metadata={"aws_region": "us-west-2"},
    )
    Environment.objects.create(
        infrastructure=infra, status="ACTIVE", vpc_id="vpc-1", cluster_arn=CLUSTER_ARN,
        alb_dns="alb.example.com", ecr_repository_url=f"{ACCOUNT_ID}.dkr.ecr.us-west-2.amazonaws.com/repo",
    )
    return Application.objects.create(
        user=user, infrastructure=infra, name="myapp", project_remote_url="https://github.com/o/r",
        project_branch="main", project_commit_hash="abcdef0123456789", port=8080,
        alloted_cpu=0.5, alloted_memory=1.0, envs={"FOO": "bar"},
    )


@pytest.fixture
def deploy(monkeypatch, platform_builder_mock_mode):
    from api.services import application_deployment_service as svc

    def _deploy(application):
        session = MockSession(region="us-west-2", account_id=ACCOUNT_ID, infra_id=str(application.infrastructure_id))
        service = svc.ApplicationDeploymentService()
        monkeypatch.setattr(service, "_create_aws_session", lambda _infra: session)
        return service.deploy_application(application)

    return _deploy


def _objects(application):
    return mock_k8s.get_mock_apis(str(application.infrastructure_id)).state.objects


def _object_body(application, kind, name):
    objects = mock_k8s.get_mock_apis(str(application.infrastructure_id)).state.objects
    for (obj_kind, _ns, obj_name), body in objects.items():
        if obj_kind == kind and obj_name == name:
            return body
    raise AssertionError(f"{kind}/{name} was never applied")


@pytest.mark.django_db
def test_full_eks_deploy_reaches_active(application, deploy):
    url = deploy(application)

    assert url == "http://alb.example.com/myapp"
    application.refresh_from_db()
    assert application.status == "ACTIVE"
    assert application.error_message is None
    assert application.runtime_refs == {
        "runtime": "eks", "namespace": "app-myapp", "configmap": "myapp-nginx",
        "deployment": "myapp", "service": "myapp", "ingress": "myapp",
        "host_ingress": "myapp-host",
    }

    kinds = {(kind, name) for kind, _ns, name in _objects(application)}
    assert ("namespace", "app-myapp") in kinds
    assert ("resourcequota", "launchpad-quota") in kinds
    assert ("limitrange", "launchpad-limits") in kinds
    assert ("networkpolicy", "default-deny-ingress") in kinds
    assert ("networkpolicy", "allow-serving-port") in kinds
    assert ("networkpolicy", "allow-egress") in kinds

    policy = _object_body(application, "networkpolicy", "allow-serving-port")
    blocks = [
        peer.ip_block.cidr
        for rule in policy.spec.ingress
        for peer in rule._from
        if peer.ip_block is not None
    ]
    assert blocks == ["10.0.0.0/24", "10.0.1.0/24"], blocks
    assert "10.0.0.0/16" not in blocks
    assert ("configmap", "myapp-nginx") in kinds
    assert ("deployment", "myapp") in kinds
    assert ("service", "myapp") in kinds
    assert ("ingress", "myapp") in kinds


@pytest.mark.django_db
def test_pod_spec_hardening_and_ingress_paths(application, deploy):
    deploy(application)
    objects = _objects(application)

    pod = objects[("deployment", "app-myapp", "myapp")].spec.template.spec
    assert pod.automount_service_account_token is False
    for container in pod.containers:
        assert container.security_context.allow_privilege_escalation is False
        assert container.security_context.capabilities.drop == ["ALL"]
    app_container, nginx = pod.containers
    assert app_container.security_context.run_as_non_root is None
    assert app_container.security_context.run_as_user is None
    assert nginx.security_context.run_as_non_root is True
    assert nginx.security_context.run_as_user == 101
    assert "pid /tmp/nginx.pid;" in " ".join(nginx.command)
    assert "daemon off;" in " ".join(nginx.command)
    cache_mount = next(m for m in nginx.volume_mounts if m.mount_path == "/var/cache/nginx")
    cache_volume = next(v for v in pod.volumes if v.name == cache_mount.name)
    assert cache_volume.empty_dir is not None
    assert app_container.resources.limits == {"cpu": "500m", "memory": "1024Mi"}
    assert nginx.ports[0].container_port == 18080
    assert nginx.readiness_probe.http_get.port == 18080

    ingress = objects[("ingress", "app-myapp", "myapp")]
    assert ingress.spec.ingress_class_name == "launchpad-alb"
    assert ingress.metadata.annotations["alb.ingress.kubernetes.io/healthcheck-path"] == "/"
    assert ingress.metadata.annotations["alb.ingress.kubernetes.io/success-codes"] == "200-499"
    assert ingress.metadata.annotations["alb.ingress.kubernetes.io/listen-ports"] == '[{"HTTP": 80}]'
    assert [p.path for p in ingress.spec.rules[0].http.paths] == ["/myapp", "/myapp/*"]

    nginx_conf = objects[("configmap", "app-myapp", "myapp-nginx")].data["nginx.conf"]
    assert "listen 18080;" in nginx_conf
    assert "X-Forwarded-Prefix /myapp" in nginx_conf


@pytest.mark.django_db
def test_redeploy_is_idempotent_and_unwinds_nothing_preexisting(application, deploy, monkeypatch):
    from api.k8s import deployer as deployer_mod

    deploy(application)
    deleted = []
    real_delete = deployer_mod.delete_object
    monkeypatch.setattr(
        deployer_mod, "delete_object",
        lambda apis, ref: (deleted.append(ref["kind"]), real_delete(apis, ref))[1],
    )
    mock_k8s.get_mock_apis(str(application.infrastructure_id)).state.available_replicas = 0
    monkeypatch.setattr(deployer_mod, "ROLLOUT_TIMEOUT_SECONDS", 0)

    with pytest.raises(deployer_mod.RolloutFailed):
        deploy(application)

    assert deleted == []
    assert ("ingress", "app-myapp", "myapp") in _objects(application)


@pytest.mark.django_db
def test_rollout_failure_harvests_events_and_unwinds_in_reverse(application, deploy, monkeypatch):
    from api.k8s import deployer as deployer_mod

    state = mock_k8s.get_mock_apis(str(application.infrastructure_id)).state
    state.available_replicas = 0
    state.container_waiting = ("ImagePullBackOff", "manifest for repo:tag not found")
    state.warning_events = [("Failed", "Error: ImagePullBackOff")]
    monkeypatch.setattr(deployer_mod, "ROLLOUT_TIMEOUT_SECONDS", 0)

    deleted = []
    real_delete = deployer_mod.delete_object
    monkeypatch.setattr(
        deployer_mod, "delete_object",
        lambda apis, ref: (deleted.append(ref["kind"]), real_delete(apis, ref))[1],
    )

    with pytest.raises(deployer_mod.RolloutFailed):
        deploy(application)

    application.refresh_from_db()
    assert application.status == "FAILED"
    assert "ImagePullBackOff" in application.error_message
    assert "manifest for repo:tag not found" in application.error_message
    assert "event Failed" in application.error_message
    assert deleted == ["ingress", "service", "deployment", "configmap", "namespace"]
    assert _objects(application) == {}


@pytest.mark.django_db
def test_deploy_uses_the_app_prefixed_namespace(application, deploy):
    from api.k8s.deployer import namespace_for

    deploy(application)

    assert namespace_for("myapp") == "app-myapp"
    assert ("namespace", "app-myapp") in {(k, n) for k, _ns, n in _objects(application)}


@pytest.mark.django_db
def test_deploy_tolerates_a_namespace_that_already_exists(application, deploy):
    from kubernetes import client as k8s

    apis = mock_k8s.get_mock_apis(str(application.infrastructure_id))
    apis.core.create_namespace(k8s.V1Namespace(metadata=k8s.V1ObjectMeta(name="app-myapp")))

    deploy(application)

    application.refresh_from_db()
    assert application.status == "ACTIVE"
    assert ("namespace", "app-myapp") in {(k, n) for k, _ns, n in _objects(application)}


@pytest.mark.django_db
def test_non_dns_safe_name_is_refused_before_any_object_is_created(application, deploy):
    application.name = "my.app"
    application.save()

    with pytest.raises(ValueError, match="not deployable on Kubernetes"):
        deploy(application)

    assert _objects(application) == {}


@pytest.mark.django_db
def test_mock_k8s_refuses_a_real_infrastructure(application):
    from api.k8s.deployer import k8s_apis

    application.infrastructure.is_mock = False
    with (
        pytest.raises(ValueError, match="Refusing mock Kubernetes access"),
        k8s_apis(MockSession(region="us-west-2", account_id=ACCOUNT_ID), application.infrastructure, "c"),
    ):
        pass


@pytest.fixture
def tls_ready_application(application, settings):
    from api.mock.mock_session import mock_eks_alb_dns
    from api.models.environment import Environment

    settings.PLATFORM_BASE_DOMAIN = "launchpad.aklamaash.me"
    infra = application.infrastructure
    infra.dns_label = "0123456789abcdef"
    infra.tls_status = "ISSUED"
    infra.dns_synced = True
    infra.https_ready = True
    infra.save()
    Environment.objects.filter(infrastructure=infra).update(
        alb_dns=mock_eks_alb_dns(str(infra.id), "us-west-2"),
    )
    return application


@pytest.mark.django_db
def test_eks_deploy_adds_a_host_rule_additively_when_infra_is_tls_ready(tls_ready_application, deploy):
    deploy(tls_ready_application)

    path_ingress = _object_body(tls_ready_application, "ingress", "myapp")
    hostname = "myapp.0123456789abcdef.launchpad.aklamaash.me"

    assert [p.path for p in path_ingress.spec.rules[0].http.paths] == ["/myapp", "/myapp/*"]
    assert path_ingress.spec.rules[0].host is None
    assert len(path_ingress.spec.rules) == 1

    host_ingress = _object_body(tls_ready_application, "ingress", "myapp-host")
    assert host_ingress.metadata.annotations["alb.ingress.kubernetes.io/listen-ports"] == '[{"HTTPS": 443}]'
    assert len(host_ingress.spec.rules) == 1
    host_rule = host_ingress.spec.rules[0]
    assert host_rule.host == hostname
    assert [p.path for p in host_rule.http.paths] == ["/"]

    tls_ready_application.refresh_from_db()
    assert tls_ready_application.host_route_applied is True
    assert tls_ready_application.runtime_refs["host_ingress"] == "myapp-host"


@pytest.mark.django_db
def test_eks_deploy_moves_health_check_and_readiness_probe_in_lockstep(tls_ready_application, deploy):
    from aws.container_config import HOST_MODE_HEALTH_CHECK_PATH

    deploy(tls_ready_application)
    objects = _objects(tls_ready_application)

    ingress = objects[("ingress", "app-myapp", "myapp")]
    assert ingress.metadata.annotations["alb.ingress.kubernetes.io/healthcheck-path"] == HOST_MODE_HEALTH_CHECK_PATH

    pod = objects[("deployment", "app-myapp", "myapp")].spec.template.spec
    _app_container, nginx = pod.containers
    assert nginx.readiness_probe.http_get.path == HOST_MODE_HEALTH_CHECK_PATH

    nginx_conf = objects[("configmap", "app-myapp", "myapp-nginx")].data["nginx.conf"]
    assert "server_name myapp.0123456789abcdef.launchpad.aklamaash.me;" in nginx_conf
    assert HOST_MODE_HEALTH_CHECK_PATH in nginx_conf


@pytest.mark.django_db
def test_eks_host_mode_disabled_flag_stays_path_only_even_when_fully_tls_ready(tls_ready_application, deploy, settings):
    from api.k8s.deployer import EKSDeployer
    from api.models.environment import Environment

    settings.EKS_HOST_MODE_ENABLED = False

    infra = tls_ready_application.infrastructure
    env = Environment.objects.get(infrastructure=infra)
    session = MockSession(region="us-west-2", account_id=ACCOUNT_ID, infra_id=str(infra.id))
    deployer = EKSDeployer(session, tls_ready_application, env)
    assert deployer.host_mode is False
    assert deployer.host_reason == "eks_host_mode_disabled"

    deploy(tls_ready_application)

    path_ingress = _object_body(tls_ready_application, "ingress", "myapp")
    assert len(path_ingress.spec.rules) == 1
    assert path_ingress.spec.rules[0].host is None
    assert ("ingress", "app-myapp", "myapp-host") not in _objects(tls_ready_application)
    tls_ready_application.refresh_from_db()
    assert tls_ready_application.host_route_applied is False


@pytest.mark.django_db
def test_eks_deploy_without_tls_ready_stays_path_only(application, deploy):
    deploy(application)

    ingress = _object_body(application, "ingress", "myapp")
    assert len(ingress.spec.rules) == 1
    assert ingress.spec.rules[0].host is None
    application.refresh_from_db()
    assert application.host_route_applied is False


@pytest.mark.django_db
def test_eks_host_mode_never_mutates_the_customer_alb(tls_ready_application, deploy, monkeypatch):
    from api.mock.mock_session import MockClient

    mutating_calls = []
    for method in ("create_rule", "delete_rule", "set_rule_priorities"):
        original = getattr(MockClient, method)

        def _spy(self, *args, _name=method, _original=original, **kwargs):
            mutating_calls.append(_name)
            return _original(self, *args, **kwargs)

        monkeypatch.setattr(MockClient, method, _spy)

    deploy(tls_ready_application)

    assert mutating_calls == []
    host_ingress = _object_body(tls_ready_application, "ingress", "myapp-host")
    assert host_ingress.metadata.annotations["alb.ingress.kubernetes.io/listen-ports"] == '[{"HTTPS": 443}]'
    tls_ready_application.refresh_from_db()
    assert tls_ready_application.host_route_applied is True


@pytest.mark.django_db
def test_eks_host_mode_fails_closed_when_the_group_alb_cannot_be_found(application, settings, deploy):
    settings.PLATFORM_BASE_DOMAIN = "launchpad.aklamaash.me"
    infra = application.infrastructure
    infra.dns_label = "0123456789abcdef"
    infra.tls_status = "ISSUED"
    infra.dns_synced = True
    infra.https_ready = True
    infra.save()

    from api.k8s.deployer import EKSDeployer
    from api.models.environment import Environment

    env = Environment.objects.get(infrastructure=infra)
    session = MockSession(region="us-west-2", account_id=ACCOUNT_ID, infra_id=str(infra.id))
    deployer = EKSDeployer(session, application, env)
    assert deployer.host_mode is True

    live_ready, live_reason = deployer._verify_eks_https_listener()
    assert live_ready is False
    assert live_reason == "eks_alb_live_check_failed"

    deploy(application)
    application.refresh_from_db()
    assert application.host_route_applied is False
    assert ("ingress", "app-myapp", "myapp-host") not in _objects(application)


@pytest.mark.django_db
def test_eks_host_mode_fails_closed_without_an_alb_dns_at_all(application, settings):
    settings.PLATFORM_BASE_DOMAIN = "launchpad.aklamaash.me"
    infra = application.infrastructure
    infra.dns_label = "0123456789abcdef"
    infra.tls_status = "ISSUED"
    infra.dns_synced = True
    infra.https_ready = True
    infra.save()

    from api.k8s.deployer import EKSDeployer
    from api.models.environment import Environment

    Environment.objects.filter(infrastructure=infra).update(alb_dns=None)
    env = Environment.objects.get(infrastructure=infra)
    session = MockSession(region="us-west-2", account_id=ACCOUNT_ID, infra_id=str(infra.id))
    deployer = EKSDeployer(session, application, env)
    assert deployer.host_mode is True

    live_ready, live_reason = deployer._verify_eks_https_listener()
    assert live_ready is False
    assert live_reason == "eks_alb_not_discovered"


@pytest.mark.django_db
def test_eks_host_mode_fails_closed_when_https_listener_is_missing(tls_ready_application, monkeypatch, deploy):
    from api.k8s import deployer as deployer_mod
    from api.models.environment import Environment

    infra = tls_ready_application.infrastructure
    env = Environment.objects.get(infrastructure=infra)
    session = MockSession(region="us-west-2", account_id=ACCOUNT_ID, infra_id=str(infra.id))

    from api.k8s import targets as targets_mod

    real_get_listener_arn = targets_mod.ALBClient.get_listener_arn

    def _no_https(self, alb_arn, port=80):
        if port == 443:
            return None
        return real_get_listener_arn(self, alb_arn, port=port)

    monkeypatch.setattr(targets_mod.ALBClient, "get_listener_arn", _no_https)

    deployer = deployer_mod.EKSDeployer(session, tls_ready_application, env)
    assert deployer.host_mode is True

    live_ready, live_reason = deployer._verify_eks_https_listener()
    assert live_ready is False
    assert live_reason == "eks_https_listener_not_applied"

    deploy(tls_ready_application)
    tls_ready_application.refresh_from_db()
    assert tls_ready_application.host_route_applied is False
    assert ("ingress", "app-myapp", "myapp-host") not in _objects(tls_ready_application)


@pytest.mark.django_db
def test_pod_template_carries_the_nginx_config_hash(application, deploy):
    import hashlib

    from api.k8s.deployer import NGINX_CONFIG_HASH_ANNOTATION

    deploy(application)
    objects = _objects(application)

    template = objects[("deployment", "app-myapp", "myapp")].spec.template
    config = objects[("configmap", "app-myapp", "myapp-nginx")].data["nginx.conf"]
    assert template.metadata.annotations[NGINX_CONFIG_HASH_ANNOTATION] == hashlib.sha256(config.encode()).hexdigest()


def _deployment(generation, observed, replicas, updated, available):
    from kubernetes import client as k8s

    return k8s.V1Deployment(
        metadata=k8s.V1ObjectMeta(generation=generation),
        spec=k8s.V1DeploymentSpec(replicas=1, selector=k8s.V1LabelSelector(), template=k8s.V1PodTemplateSpec()),
        status=k8s.V1DeploymentStatus(
            observed_generation=observed, replicas=replicas, updated_replicas=updated, available_replicas=available,
        ),
    )


@pytest.mark.parametrize("state,complete", [
    ((2, 1, 1, 1, 1), False),
    ((2, 2, 2, 1, 1), False),
    ((2, 2, 1, 1, 0), False),
    ((2, 2, 1, 1, 1), True),
])
def test_rollout_complete_waits_for_the_new_generation_to_replace_the_old(state, complete):
    from api.k8s.deployer import _rollout_complete

    assert _rollout_complete(_deployment(*state)) is complete


def _app_security_context(application):
    pod = _objects(application)[("deployment", "app-myapp", "myapp")].spec.template.spec
    return pod.containers[0].security_context


@pytest.mark.django_db
@pytest.mark.parametrize("port", [1, 80, 1023])
def test_low_port_adds_only_net_bind_service(application, deploy, port):
    application.port = port
    application.save(update_fields=["port"])
    deploy(application)
    context = _app_security_context(application)
    assert context.capabilities.drop == ["ALL"]
    assert context.capabilities.add == ["NET_BIND_SERVICE"]
    assert context.allow_privilege_escalation is False


@pytest.mark.django_db
@pytest.mark.parametrize("port", [1024, 8080])
def test_unprivileged_port_adds_no_capability(application, deploy, port):
    application.port = port
    application.save(update_fields=["port"])
    deploy(application)
    context = _app_security_context(application)
    assert context.capabilities.drop == ["ALL"]
    assert not context.capabilities.add
