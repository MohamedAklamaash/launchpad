"""EC2 (Docker host) workers and cron jobs: what Launchpad sends to the instance over SSM Run Command."""
import base64
import re
import uuid
from types import SimpleNamespace

import pytest
from shared.cloud_catalog import CRON, WORKER

from api.jobs.names import job_container_name
from api.jobs.runners.ec2 import Ec2JobRunner, last_run_from
from api.jobs.types import BuiltImage

IMAGE = BuiltImage(tag="job-abc", destination="123456789012.dkr.ecr.us-east-1.amazonaws.com/repo:job-abc")


class FakeHost:
    def __init__(self):
        self.scripts = []
        self.inbound = None
        self.outputs = []

    def _environment(self, application):
        return SimpleNamespace(ecr_repository_url="123456789012.dkr.ecr.us-east-1.amazonaws.com/repo")

    def prepare_host(self, application, environment, inbound=True):
        self.inbound = inbound
        return SimpleNamespace(region_name="us-east-1"), "i-0abc", "/launchpad/env/job", ({"DB_URL": "x"}, [])

    def _run(self, session, instance_id, script):
        self.scripts.append(script)
        return self.outputs.pop(0) if self.outputs else ""

    def _session(self, infrastructure):
        return SimpleNamespace(region_name="us-east-1")

    def _instance_id(self, application):
        return "i-0abc"


@pytest.fixture
def runner():
    runner = Ec2JobRunner()
    runner.host = FakeHost()
    return runner


def _app(kind, **config):
    from api.models.application import Application
    from api.models.infrastructure import Infrastructure

    return Application(
        id=uuid.uuid4(), infrastructure=Infrastructure(id=uuid.uuid4(), name="i", cloud_provider="aws"), name="reports", kind=kind, envs={"A": "1"},
        start_command="python run.py --now", job_config=config, is_sleeping=False,
        project_remote_url="x", project_branch="main",
    )


def _decoded(script):
    return {m.group(2): base64.b64decode(m.group(1)).decode() for m in re.finditer(r"echo (\S+) \| base64 -d > (\S+)", script)}


def _save_stub(monkeypatch):
    monkeypatch.setattr("api.models.application.Application.save", lambda self, **kw: None)


def test_a_worker_is_a_restarting_container_with_no_published_port_and_no_inbound_rule(runner, monkeypatch):
    _save_stub(monkeypatch)
    app = _app(WORKER)

    runner.deploy(None, app, IMAGE)

    [script] = runner.host.scripts
    run = next(line for line in script.splitlines() if line.startswith("docker run"))
    assert "--restart unless-stopped" in run and " -p " not in run
    assert run.endswith("python run.py --now >/dev/null")
    assert "curl" not in script and "--env-file" in run
    assert runner.host.inbound is False
    assert app.service_arn == "i-0abc"
    [env] = [text for path, text in _decoded(script).items() if path.endswith("worker.env")]
    assert env == "A=1\nDB_URL=x\n"


def test_a_cron_job_is_a_systemd_timer_running_a_one_shot_docker_run(runner, monkeypatch):
    _save_stub(monkeypatch)
    app = _app(CRON, schedule="30 9 * * 1-5", timezone="America/New_York", concurrency_policy="forbid",
               timeout_seconds=600, retries=2)

    runner.deploy(None, app, IMAGE)

    name = job_container_name(app)
    [script] = runner.host.scripts
    files = _decoded(script)
    timer = files[f"/etc/systemd/system/{name}.timer"]
    assert "OnCalendar=Mon,Tue,Wed,Thu,Fri *-*-* 09:30:00 America/New_York" in timer
    assert "Persistent=false" in timer
    assert "Type=oneshot" in files[f"/etc/systemd/system/{name}.service"]
    run = files[f"/opt/launchpad/jobs/{name}.sh"]
    assert "flock -n 9" in run and "docker rm -f" not in run
    assert "seq 1 3" in run and "timeout -s TERM 600 docker run --rm" in run
    assert run.rstrip().endswith("exit $rc") and "python run.py --now" in run
    assert f"systemctl enable {name}.timer" in script and f"systemctl restart {name}.timer" in script
    assert app.job_state["unit"] == name


def test_the_replace_policy_removes_the_previous_container_and_waits_for_the_lock(runner, monkeypatch):
    _save_stub(monkeypatch)
    app = _app(CRON, schedule="0 3 * * *", timezone="UTC", concurrency_policy="replace", timeout_seconds=60, retries=0)

    runner.deploy(None, app, IMAGE)

    run = next(text for path, text in _decoded(runner.host.scripts[0]).items() if path.endswith(".sh"))
    assert f"docker rm -f {job_container_name(app)}" in run and "flock -w 30 9" in run and "flock -n" not in run


def test_installing_twice_sends_the_same_idempotent_script(runner, monkeypatch):
    _save_stub(monkeypatch)
    app = _app(CRON, schedule="0 3 * * *", timezone="UTC", concurrency_policy="forbid", timeout_seconds=60, retries=0)

    runner.deploy(None, app, IMAGE)
    runner.deploy(None, app, IMAGE)

    assert runner.host.scripts[0] == runner.host.scripts[1]


def test_run_history_is_the_last_run_the_timer_started(runner):
    app = _app(CRON, schedule="0 3 * * *")
    app.job_state = {"unit": "lp-job-reports-abc"}
    runner.host.outputs = [
        ("ActiveState=inactive\nResult=exit-code\nExecMainStatus=3\n"
        "ExecMainStartTimestamp=@1767070800\nExecMainExitTimestamp=@1767070842\n"),
    ]

    [run] = runner.runs(app, 5)

    assert (run.status, run.exit_code, run.duration_seconds) == ("failed", 3, 42)
    assert "--timestamp=unix lp-job-reports-abc.service" in runner.host.scripts[0]


def test_a_unit_that_never_ran_or_is_running_is_reported_as_such():
    assert last_run_from({"ActiveState": "inactive", "Result": "success", "ExecMainExitTimestamp": "@0"}) is None
    assert last_run_from({"ActiveState": "activating", "ExecMainStartTimestamp": "@1767070800"}).status == "running"
    assert last_run_from({"ActiveState": "inactive", "Result": "success", "ExecMainStatus": "0",
                          "ExecMainStartTimestamp": "@1767070800", "ExecMainExitTimestamp": "@1767070801"}).status == "succeeded"


def test_a_sleeping_cron_app_reports_no_runs_without_reaching_the_instance(runner):
    app = _app(CRON, schedule="0 3 * * *")
    app.job_state = {"unit": "u"}
    app.is_sleeping = True

    assert runner.runs(app, 5) == []
    assert runner.host.scripts == []


def _instance_app():
    saved = []
    return SimpleNamespace(
        id=uuid.uuid4(), infrastructure_id=uuid.uuid4(), infrastructure=SimpleNamespace(), name="reports", kind=CRON,
        desired_count=1, error_message=None,
        is_sleeping=False, status="ACTIVE", save=lambda **kwargs: saved.append(kwargs["update_fields"]), saved=saved,
    )


def test_sleep_stops_the_instance_which_pauses_the_timer_and_wake_starts_it_again(runner, monkeypatch):
    from unittest.mock import MagicMock

    from api.jobs import lifecycle

    ec2 = MagicMock()
    runner.host._session = lambda _infra: SimpleNamespace(region_name="us-east-1", client=lambda _name: ec2)
    runner.host._wait_online = MagicMock()
    monkeypatch.setattr(lifecycle, "resolve_runner", lambda _app: runner)
    queued = []
    monkeypatch.setattr(
        "api.services.deployment_queue.DeploymentQueue.enqueue_wake", lambda *args: queued.append(args),
    )
    app = _instance_app()

    lifecycle.sleep_background(app)
    ec2.stop_instances.assert_called_once_with(InstanceIds=["i-0abc"])
    assert (app.status, app.is_sleeping) == ("SLEEPING", True)

    lifecycle.wake_background(app)
    assert app.status == "DEPLOYING" and len(queued) == 1
    ec2.start_instances.assert_not_called()

    lifecycle.complete_wake_background(app)
    ec2.start_instances.assert_called_once_with(InstanceIds=["i-0abc"])
    runner.host._wait_online.assert_called_once()
    assert (app.status, app.is_sleeping) == ("ACTIVE", False)
