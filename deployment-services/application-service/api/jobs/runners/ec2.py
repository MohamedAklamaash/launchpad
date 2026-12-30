"""EC2 (Docker host): the app's instance runs a worker as a container with a restart policy, and a cron
job as a systemd timer that starts a one-shot unit running `docker run --rm`. Both are installed with SSM
Run Command, idempotently, and live on the app's own instance, so terminating it on delete removes them.
Sleeping stops the instance, which also pauses the timer."""
import base64
import logging
import shlex
from datetime import datetime, timezone
from typing import ClassVar

from api.build_commands import runtime_command
from api.common.naming import image_ref
from api.jobs import cron
from api.jobs.names import job_container_name
from api.jobs.runners.base import JobRunner
from api.jobs.types import FAILED, RUNNING, SUCCEEDED, UNKNOWN, JobRun
from api.runtimes.ec2 import (
    DB_ENV_FILE,
    Ec2DockerRuntime,
    Ec2RuntimeError,
    _database_secret_lines,
    secret_bindings,
)
from shared.cloud_catalog import CRON

logger = logging.getLogger(__name__)

JOBS_DIR = "/opt/launchpad/jobs"
UNIT_DIR = "/etc/systemd/system"
WORKER_SETTLE_SECONDS = 5


def _b64(text) -> str:
    return base64.b64encode(text.encode()).decode()


def _env_file(envs, db_env) -> str:
    merged = {**{str(k): str(v) for k, v in (envs or {}).items()}, **db_env}
    for key, value in merged.items():
        if "\n" in value:
            raise Ec2RuntimeError(f"Environment variable {key} has a newline, which a Docker host cannot carry")
    return "".join(f"{k}={v}\n" for k, v in sorted(merged.items()))


def _login_and_pull(region, registry, image) -> list:
    return [
        (f"aws ecr get-login-password --region {shlex.quote(region)} | "
         f"docker login --username AWS --password-stdin {shlex.quote(registry)} >/dev/null"),
        f"docker pull {shlex.quote(image)} >/dev/null",
    ]


def _command(args) -> str:
    return " ".join(shlex.quote(a) for a in args)


def _concurrency_lines(name, replace) -> list:
    if replace:
        return [f"docker rm -f {shlex.quote(name)} >/dev/null 2>&1 || true", "flock -w 30 9 || exit 1"]
    return ["flock -n 9 || { echo 'previous run still active, skipping this one'; exit 0; }"]


def worker_script(*, image, registry, region, log_group, stream, env_file, args, secrets=()) -> str:
    bindings = secret_bindings(secrets)
    db_flag = f"--env-file {DB_ENV_FILE} " if bindings else ""
    return "\n".join([
        "set -eu",
        *(_database_secret_lines(region, bindings) if bindings else []),
        "cloud-init status --wait >/dev/null 2>&1 || true",
        "for i in $(seq 1 60); do systemctl is-active --quiet docker && break; sleep 3; done",
        f"umask 077; mkdir -p {JOBS_DIR}",
        f"echo {_b64(env_file)} | base64 -d > {JOBS_DIR}/worker.env",
        *_login_and_pull(region, registry, image),
        "docker rm -f app >/dev/null 2>&1 || true",
        (f"docker run -d --name app --restart unless-stopped --env-file {JOBS_DIR}/worker.env {db_flag}"
         f"--log-driver awslogs --log-opt awslogs-region={shlex.quote(region)} "
         f"--log-opt awslogs-group={shlex.quote(log_group)} --log-opt awslogs-stream={shlex.quote(stream)} "
         f"{shlex.quote(image)} {_command(args)} >/dev/null"),
        f"sleep {WORKER_SETTLE_SECONDS}",
        ("if [ \"$(docker inspect -f '{{.State.Running}}' app)\" != true ]; then "
        "docker logs --tail 40 app 2>&1 || true; echo 'the worker exited right after starting'; exit 1; fi"),
    ])


def run_script(*, name, image, registry, region, log_group, config, args, secrets=()) -> str:
    bindings = secret_bindings(secrets)
    attempts = int(config.get("retries", 0)) + 1
    return "\n".join([
        "#!/bin/bash",
        "set -u",
        f"exec 9>/run/lock/{name}.lock",
        *_concurrency_lines(name, config.get("concurrency_policy") == "replace"),
        *_login_and_pull(region, registry, image),
        *(_database_secret_lines(region, bindings) if bindings else []),
        "rc=1",
        f"for attempt in $(seq 1 {attempts}); do",
        (f"  timeout -s TERM {int(config.get('timeout_seconds', 3600))} docker run --rm --name {shlex.quote(name)} "
         f"--env-file {JOBS_DIR}/{name}.env {'--env-file ' + DB_ENV_FILE + ' ' if bindings else ''}"
         f"--log-driver awslogs --log-opt awslogs-region={shlex.quote(region)} "
         f"--log-opt awslogs-group={shlex.quote(log_group)} --log-opt awslogs-stream=job/{shlex.quote(name)} "
         f"{shlex.quote(image)} {_command(args)}"),
        "  rc=$?",
        "  [ $rc -eq 0 ] && break",
        "done",
        "exit $rc",
    ]) + "\n"


def timer_units(name, config) -> tuple:
    service = (
        f"[Unit]\nDescription=Launchpad cron job {name}\nAfter=docker.service\nRequires=docker.service\n\n"
        f"[Service]\nType=oneshot\nExecStart={JOBS_DIR}/{name}.sh\n"
    )
    calendar = cron.to_systemd(config["schedule"], config.get("timezone") or "UTC")
    timer = (
        f"[Unit]\nDescription=Launchpad cron schedule {name}\n\n"
        f"[Timer]\nOnCalendar={calendar}\nAccuracySec=1s\nPersistent=false\n\n[Install]\nWantedBy=timers.target\n"
    )
    return service, timer


def install_script(*, name, env_file, run, service, timer) -> str:
    return "\n".join([
        "set -eu",
        "cloud-init status --wait >/dev/null 2>&1 || true",
        "for i in $(seq 1 60); do systemctl is-active --quiet docker && break; sleep 3; done",
        f"umask 077; mkdir -p {JOBS_DIR}",
        f"echo {_b64(env_file)} | base64 -d > {JOBS_DIR}/{name}.env",
        f"echo {_b64(run)} | base64 -d > {JOBS_DIR}/{name}.sh && chmod 700 {JOBS_DIR}/{name}.sh",
        f"echo {_b64(service)} | base64 -d > {UNIT_DIR}/{name}.service",
        f"echo {_b64(timer)} | base64 -d > {UNIT_DIR}/{name}.timer",
        "systemctl daemon-reload",
        f"systemctl enable {name}.timer >/dev/null 2>&1",
        f"systemctl restart {name}.timer",
        f"systemctl is-active {name}.timer",
    ])


def _parse_show(output) -> dict:
    return dict(line.split("=", 1) for line in output.splitlines() if "=" in line)


def _unix_time(value) -> datetime | None:
    stamp = (value or "").lstrip("@")
    return datetime.fromtimestamp(int(stamp), tz=timezone.utc) if stamp.isdigit() and int(stamp) > 0 else None


def last_run_from(show) -> JobRun | None:
    started = _unix_time(show.get("ExecMainStartTimestamp"))
    if show.get("ActiveState") in ("activating", "active"):
        return JobRun(started, None, None, RUNNING)
    finished = _unix_time(show.get("ExecMainExitTimestamp"))
    if finished is None:
        return None
    result, code = show.get("Result"), show.get("ExecMainStatus")
    exit_code = int(code) if code and code.isdigit() else None
    status = SUCCEEDED if result == "success" else FAILED if result else UNKNOWN
    return JobRun(started, finished, exit_code, status)


class Ec2JobRunner(JobRunner):
    label = "EC2 (Docker host)"
    enforces: ClassVar[dict] = {"timeout": True, "retries": True}
    records_history = True
    async_wake = True

    def __init__(self):
        self.host = Ec2DockerRuntime()

    def deploy(self, service, application, image) -> None:
        host = self.host
        environment = host._environment(application)
        session, instance_id, log_group, injections = host.prepare_host(application, environment, inbound=False)
        db_env, db_secrets = injections
        registry = environment.ecr_repository_url.split("/", 1)[0]
        region = session.region_name
        image_uri = image.destination or image_ref(environment.ecr_repository_url, application.name, image.tag)
        args = runtime_command(application) or []
        env_file = _env_file(application.envs, db_env)
        if application.kind == CRON:
            name = job_container_name(application)
            run = run_script(
                name=name, image=image_uri, registry=registry, region=region, log_group=log_group,
                config=application.job_config, args=args, secrets=db_secrets,
            )
            service_unit, timer = timer_units(name, application.job_config)
            host._run(session, instance_id, install_script(
                name=name, env_file=env_file, run=run, service=service_unit, timer=timer,
            ))
            application.job_state = {**(application.job_state or {}), "unit": name}
        else:
            host._run(session, instance_id, worker_script(
                image=image_uri, registry=registry, region=region, log_group=log_group,
                stream=f"worker/{instance_id}", env_file=env_file, args=args, secrets=db_secrets,
            ))
        application.service_arn = instance_id
        application.save(update_fields=["service_arn", "job_state"])

    def sleep(self, application) -> int | None:
        instance_id = self.host._instance_id(application)
        self.host._session(application.infrastructure).client("ec2").stop_instances(InstanceIds=[instance_id])
        return None

    def wake(self, application) -> None:
        host = self.host
        session = host._session(application.infrastructure)
        ec2 = session.client("ec2")
        instance_id = host._instance_id(application)
        ec2.get_waiter("instance_stopped").wait(InstanceIds=[instance_id], WaiterConfig={"Delay": 5, "MaxAttempts": 60})
        ec2.start_instances(InstanceIds=[instance_id])
        ec2.get_waiter("instance_running").wait(InstanceIds=[instance_id], WaiterConfig={"Delay": 5, "MaxAttempts": 60})
        host._wait_online(session, instance_id)

    def runs(self, application, limit) -> list:
        name = (application.job_state or {}).get("unit")
        if application.kind != CRON or not name or application.is_sleeping:
            return []
        host = self.host
        try:
            output = host._run(
                host._session(application.infrastructure), host._instance_id(application),
                f"systemctl show --timestamp=unix {name}.service -p ActiveState -p Result -p ExecMainStatus "
                "-p ExecMainStartTimestamp -p ExecMainExitTimestamp",
            )
        except Ec2RuntimeError:
            return []
        run = last_run_from(_parse_show(output))
        return [run] if run else []

    def worker_running(self, application) -> bool | None:
        if application.kind == CRON or application.is_sleeping:
            return None
        host = self.host
        try:
            output = host._run(
                host._session(application.infrastructure), host._instance_id(application),
                "docker inspect -f '{{.State.Running}}' app",
            )
        except Ec2RuntimeError:
            return False
        return output.strip() == "true"

