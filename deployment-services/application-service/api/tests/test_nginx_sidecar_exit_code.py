import base64
import shutil
import subprocess
import uuid
from unittest.mock import MagicMock

import pytest
from aws.ecs import NGINX_SIDECAR_IMAGE, ECSClient


def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        subprocess.run(["docker", "info"], capture_output=True, timeout=10, check=True)
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _docker_available(), reason="docker not available")


@pytest.fixture(scope="module", autouse=True)
def _nginx_image_pulled():
    pull = subprocess.run(["docker", "pull", "-q", NGINX_SIDECAR_IMAGE], capture_output=True, text=True,
                          timeout=120, check=False)
    if pull.returncode != 0:
        pytest.skip(f"could not pull {NGINX_SIDECAR_IMAGE}: {pull.stderr.strip()[:200]}")

BROKEN_CONF = "events {} http { this is not valid nginx config {{{ }"


def _nginx_sidecar_shell(container_port: int) -> str:
    ecs = ECSClient.__new__(ECSClient)
    ecs.client = MagicMock()
    ecs.client.meta.region_name = "us-east-1"
    ecs.client.register_task_definition.return_value = {
        "taskDefinition": {"taskDefinitionArn": "arn:x"}
    }
    ecs.create_task_definition(
        family="myapp", image="img:latest", cpu=0.25, memory=0.5, envs={},
        execution_role_arn="arn:x", container_port=container_port, app_name="myapp",
    )
    container_defs = ecs.client.register_task_definition.call_args.kwargs["containerDefinitions"]
    nginx_container = next(c for c in container_defs if c["name"].endswith("-nginx"))
    return nginx_container["command"][-1]


def test_nginx_sidecar_exits_nonzero_when_nginx_t_fails():
    shell = _nginx_sidecar_shell(container_port=8000)
    b64 = base64.b64encode(BROKEN_CONF.encode()).decode()
    script = f"NGINX_CONFIG_B64='{b64}'\n{shell}\n"

    result = subprocess.run(
        ["docker", "run", "--rm", NGINX_SIDECAR_IMAGE, "/bin/sh", "-c", script],
        capture_output=True, text=True, timeout=20, check=False,
    )

    assert result.returncode != 0, (
        f"sidecar exited 0 on a broken nginx config — stdout={result.stdout!r} "
        f"stderr={result.stderr!r}"
    )
    assert "nginx config test failed" in result.stdout


def test_nginx_sidecar_keeps_running_when_nginx_t_passes():
    container_port = 9000
    shell = _nginx_sidecar_shell(container_port=container_port)
    app_stand_in_conf = (
        "events {} http { "
        "server { listen 80; location / { return 200; } } "
        f"server {{ listen {container_port}; location / {{ return 200; }} }} "
        "}"
    )
    b64 = base64.b64encode(app_stand_in_conf.encode()).decode()
    script = f"NGINX_CONFIG_B64='{b64}'\n{shell}\n"
    name = f"nginx-sidecar-test-{uuid.uuid4().hex[:8]}"

    proc = subprocess.Popen(
        ["docker", "run", "--rm", "--name", name, NGINX_SIDECAR_IMAGE, "/bin/sh", "-c", script],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        proc.wait(timeout=6)
        pytest.fail(
            f"sidecar exited early with rc={proc.returncode}: {proc.stdout.read()}"
        )
    except subprocess.TimeoutExpired:
        pass
    finally:
        subprocess.run(["docker", "kill", name], capture_output=True, check=False)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
