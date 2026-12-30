"""A container may listen on any port from 1 to 65535: validation, the ECS sidecar, the EC2 publish mapping."""
import base64

import pytest

from api.mock.mock_session import MockClient, MockSession
from api.runtimes.ec2 import container_script
from api.serializers.application import ApplicationCreateSerializer

BASE = {
    "name": "myapp",
    "infrastructure_id": "00000000-0000-0000-0000-000000000001",
    "project_remote_url": "https://github.com/o/r",
    "project_branch": "main",
}


def _port_errors(port):
    serializer = ApplicationCreateSerializer(data={**BASE, "port": port}, context={"compute_type": "eks"})
    serializer.is_valid()
    return serializer.errors.get("port")


@pytest.mark.parametrize("port", [1, 80, 443, 1023, 1024, 8080, 65535])
def test_serializer_accepts_every_valid_port(port):
    assert _port_errors(port) is None


@pytest.mark.parametrize("port", [0, -1, 65536, "http", 80.5])
def test_serializer_rejects_invalid_ports(port):
    assert _port_errors(port)


def test_ec2_publishes_a_port_80_container_on_host_port_80():
    script = container_script(
        image="r/i:t", registry="r", region="us-east-2", port=80, log_group="/g", stream="s", env={},
    )
    assert "-p 80:80 " in script


def _register(monkeypatch, port):
    from aws.ecs import ECSClient

    captured = {}
    original = MockClient.register_task_definition

    def spy(self, **kwargs):
        captured.update(kwargs)
        return original(self, **kwargs)

    monkeypatch.setattr(MockClient, "register_task_definition", spy)
    ECSClient(MockSession(region="us-west-2", account_id="000000000000")).create_task_definition(
        family="api-task", image="img:latest", cpu=0.25, memory=0.5, envs={},
        execution_role_arn="arn:aws:iam::000000000000:role/exec", container_port=port, app_name="api",
    )
    return {c["name"]: c for c in captured["containerDefinitions"]}


def test_ecs_app_on_port_80_moves_the_sidecar_off_80(monkeypatch):
    containers = _register(monkeypatch, 80)
    nginx = containers["api-task-nginx"]
    config = base64.b64decode(nginx["environment"][0]["value"]).decode()
    assert containers["api-task"]["portMappings"][0]["containerPort"] == 80
    assert nginx["portMappings"][0]["containerPort"] == 18080
    assert "listen 18080;" in config
    assert "127.0.0.1:80 " in config


def test_ecs_other_ports_keep_the_sidecar_on_80(monkeypatch):
    containers = _register(monkeypatch, 8080)
    assert containers["api-task-nginx"]["portMappings"][0]["containerPort"] == 80


class _Ecs:
    def __init__(self, existing):
        self.existing = existing
        self.calls = []

    def describe_services(self, **kwargs):
        return {"services": [self.service] if self.existing else []}

    def create_service(self, **kwargs):
        self.calls.append(kwargs)
        return {"service": {"serviceArn": "arn"}}

    def update_service(self, **kwargs):
        self.calls.append(kwargs)


def _call(port, existing=None, describe_fails=False):
    from aws.ecs import ECSClient

    ecs = ECSClient(MockSession(region="us-west-2", account_id="000000000000"))
    ecs.client = _Ecs(existing is not None)
    if existing is not None:
        ecs.client.service = {"status": "ACTIVE", "serviceArn": "arn", **existing}
    if describe_fails:
        def boom(**kwargs):
            raise RuntimeError("denied")
        ecs.client.describe_services = boom
    ecs.create_service("c", "s", "td", "tg", ["sn"], ["sg"], "api-task", container_port=port, use_nginx=True)
    return ecs.client.calls[0]


def _lb(port):
    return {"targetGroupArn": "tg", "containerName": "api-task-nginx", "containerPort": port}


def test_first_deploy_on_port_80_creates_the_service_with_the_moved_sidecar():
    assert _call(80)["loadBalancers"] == [_lb(18080)]
    assert _call(8080)["loadBalancers"] == [_lb(80)]


def test_update_with_an_unchanged_load_balancer_sends_none():
    assert "loadBalancers" not in _call(8080, {"loadBalancers": [_lb(80)]})
    assert "loadBalancers" not in _call(80, {"loadBalancers": [_lb(18080)]})


def test_update_from_8080_to_80_repoints_the_load_balancer():
    assert _call(80, {"loadBalancers": [_lb(80)]})["loadBalancers"] == [_lb(18080)]


def test_update_when_the_service_reports_no_load_balancer_info_sends_none():
    assert "loadBalancers" not in _call(80, {})


def test_failed_describe_falls_back_to_creating_without_touching_an_update():
    call = _call(80, {"loadBalancers": [_lb(80)]}, describe_fails=True)
    assert call["loadBalancers"] == [_lb(18080)]
