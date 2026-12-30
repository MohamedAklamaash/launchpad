"""Real EC2 (Docker host) runtime, mock-verified: the AWS session is faked. The real run is recorded
in docs/REAL_RUN.md; these pin the container command, naming, tagging and cleanup order."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from api.runtimes import registry
from api.runtimes.ec2 import (
    HEALTH_LOOP,
    Ec2DockerRuntime,
    Ec2RuntimeError,
    container_script,
    environment_name,
    log_group_for,
)

ENVIRONMENT = SimpleNamespace(
    ecr_repository_url="123456789012.dkr.ecr.us-east-2.amazonaws.com/infra-0193a6f2-abcd1234-repo",
    vpc_id="vpc-1",
)
APPLICATION = SimpleNamespace(name="Hello App", envs={"GREETING": "hi there", "Q": "a'b"}, port=8080)


def test_names_follow_the_environment_repository():
    assert environment_name(ENVIRONMENT) == "infra-0193a6f2-abcd1234"
    assert log_group_for(ENVIRONMENT, APPLICATION) == "/launchpad/infra-0193a6f2-abcd1234/hello-app"
    with pytest.raises(Ec2RuntimeError):
        environment_name(SimpleNamespace(ecr_repository_url="x/other"))


def test_container_script_pulls_from_the_infra_registry_and_ships_logs():
    script = container_script(
        image="123456789012.dkr.ecr.us-east-2.amazonaws.com/r:t", registry="123456789012.dkr.ecr.us-east-2.amazonaws.com",
        region="us-east-2", port=8080, log_group="/launchpad/e/app", stream="app/i-1", env={"Q": "a'b", "A": "1"},
    )
    assert "docker login --username AWS --password-stdin 123456789012.dkr.ecr.us-east-2.amazonaws.com" in script
    assert "-p 80:8080" in script and "--restart unless-stopped" in script
    assert "--log-driver awslogs" in script and "awslogs-group=/launchpad/e/app" in script
    assert "'Q=a'\"'\"'b'" in script
    assert script.endswith(HEALTH_LOOP)


def _client_error(code):
    return ClientError({"Error": {"Code": code, "Message": code}}, "op")


def test_cleanup_terminates_then_deletes_group_then_logs_and_is_idempotent():
    order = []
    ec2, logs = MagicMock(), MagicMock()
    ec2.terminate_instances.side_effect = lambda **kw: order.append("terminate")
    attempts = iter([_client_error("DependencyViolation"), None])

    def delete_group(**kw):
        outcome = next(attempts)
        if outcome:
            raise outcome
        order.append("sg")

    ec2.delete_security_group.side_effect = delete_group
    logs.delete_log_group.side_effect = lambda **kw: order.append("logs")
    session = MagicMock()
    session.client.side_effect = lambda name: {"ec2": ec2, "logs": logs}[name]
    import api.runtimes.ec2 as module
    module.time.sleep = lambda s: None
    Ec2DockerRuntime().cleanup(session, {
        "runtime": "ec2", "instance_id": "i-1", "security_group_id": "sg-1", "log_group": "/launchpad/e/app",
    })
    assert order == ["terminate", "sg", "logs"]
    assert ec2.delete_security_group.call_count == 2
    ec2.get_waiter.assert_called_with("instance_terminated")

    ec2.delete_security_group.side_effect = _client_error("InvalidGroup.NotFound")
    logs.delete_log_group.side_effect = _client_error("ResourceNotFoundException")
    ec2.terminate_instances.side_effect = _client_error("InvalidInstanceID.NotFound")
    Ec2DockerRuntime().cleanup(session, {"instance_id": "i-1", "security_group_id": "sg-1", "log_group": "g"})


def test_registry_resolves_the_runtime_that_owns_a_ref():
    assert isinstance(registry.runtime_by_ref("ec2"), Ec2DockerRuntime)
    assert registry.runtime_by_ref("eks") is None and registry.runtime_by_ref(None) is None


@pytest.mark.parametrize("mock,provider,expected", [(False, "aws", True), (True, "aws", False)])
def test_real_runtime_for_an_aws_vm_needs_no_provider_listing(settings, mock, provider, expected):
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    infra = SimpleNamespace(is_mock=mock, cloud_provider=provider, compute_type="ec2")
    assert isinstance(registry.real_runtime_for(infra), Ec2DockerRuntime) is expected


def test_aws_containers_still_use_the_native_path(settings):
    settings.REAL_PROVISIONING_PROVIDERS = frozenset()
    assert registry.real_runtime_for(SimpleNamespace(is_mock=False, cloud_provider="aws", compute_type="ecs_fargate")) is None
    assert registry.real_runtime_for(SimpleNamespace(is_mock=False, cloud_provider="gcp", compute_type="cloud_run")) is None


def _cleanup_session(ec2, logs):
    session = MagicMock()
    session.client.side_effect = lambda name: {"ec2": ec2, "logs": logs}[name]
    return session


def test_cleanup_terminates_an_instance_launched_but_never_recorded():
    ec2, logs = MagicMock(), MagicMock()
    ec2.describe_instances.return_value = {"Reservations": [{"Instances": [{"InstanceId": "i-orphan"}]}]}
    Ec2DockerRuntime().cleanup(_cleanup_session(ec2, logs), {
        "runtime": "ec2", "app_id": "app-1", "security_group_id": "sg-1", "log_group": "g",
    })
    filters = {f["Name"]: f["Values"] for f in ec2.describe_instances.call_args.kwargs["Filters"]}
    assert filters["tag:launchpad:app-id"] == ["app-1"] and "terminated" not in filters["instance-state-name"]
    ec2.terminate_instances.assert_called_once_with(InstanceIds=["i-orphan"])
    ec2.delete_security_group.assert_called_once_with(GroupId="sg-1")


def test_cleanup_failure_names_leftovers_runs_the_other_steps_and_keeps_the_group():
    ec2, logs = MagicMock(), MagicMock()
    ec2.terminate_instances.side_effect = _client_error("UnauthorizedOperation")
    with pytest.raises(Ec2RuntimeError, match="instance i-1"):
        Ec2DockerRuntime().cleanup(_cleanup_session(ec2, logs), {
            "instance_id": "i-1", "security_group_id": "sg-1", "log_group": "g",
        })
    ec2.delete_security_group.assert_not_called()
    logs.delete_log_group.assert_called_once_with(logGroupName="g")
