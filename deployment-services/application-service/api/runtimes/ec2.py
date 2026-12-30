"""Real EC2 (Docker host) runtime: one instance per application, in the customer's account.

infrastructure-service provisions the shared network, instance profile and registry; this runtime
launches the application's instance (machine size from the catalog), starts the container on it
with SSM Run Command and reads its logs from CloudWatch. The URL is the instance's public DNS name
over HTTP on port 80: an ALB costs more than the instance it would front and an Elastic IP cannot be
audited under the account's service control policy, so the URL changes when the instance is stopped
and started (wake refreshes it). Everything it creates carries the launchpad:infra / launchpad:app tags.
"""
import json
import logging
import shlex
import time

from botocore.exceptions import ClientError
from django.conf import settings
from django.db import transaction
from shared.aws.cost_tags import TAG_APP_KEY, TAG_INFRA_KEY, TAG_MANAGED_KEY
from shared.cloud_catalog import default_machine_size
from shared.errors.deploy_errors import sanitize_deploy_error
from shared.tag_contract import tag_key

from api.build_commands import runtime_command
from api.common.naming import app_slug, image_ref
from api.models.environment import Environment
from api.services.deployment_database_env import DeploymentDatabaseEnvMixin

logger = logging.getLogger(__name__)

TAG_APP_ID_KEY = tag_key("aws", "app-id")
LIVE_STATES = ["pending", "running", "stopping", "stopped"]
AMI_PARAMETER = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
PUBLIC_PORT = 80
LOG_LINES = 200
LOG_RETENTION_DAYS = 14
SSM_ONLINE_SECONDS = 420
COMMAND_SECONDS = 300
SG_DELETE_SECONDS = 180
DB_ENV_FILE = "/run/launchpad-app.env"
SECRET_TO_ENV = (
    "import json, sys\n"
    "secret = json.load(sys.stdin)\n"
    "for key, name in json.loads(sys.argv[1]).items():\n"
    "    value = str(secret[key])\n"
    "    if '\\n' in value:\n"
    "        sys.exit('secret value for ' + name + ' has a newline')\n"
    "    print(name + '=' + value)\n"
)
USER_DATA = "#!/bin/bash\nset -eu\ndnf install -y docker\nsystemctl enable --now docker\n"
FINISHED = {"Success", "Failed", "Cancelled", "TimedOut"}


class Ec2RuntimeError(ValueError):
    pass


def environment_name(environment) -> str:
    repository = (environment.ecr_repository_url or "").rsplit("/", 1)[-1]
    if not repository.endswith("-repo"):
        raise Ec2RuntimeError("Environment has no registry repository; reprovision the infrastructure")
    return repository[: -len("-repo")]


def log_group_for(environment, application) -> str:
    return f"/launchpad/{environment_name(environment)}/{app_slug(application.name)}"


def _tags(infrastructure, application, name) -> list:
    return [
        {"Key": TAG_APP_ID_KEY, "Value": str(application.id)},
        {"Key": TAG_INFRA_KEY, "Value": str(infrastructure.id)},
        {"Key": TAG_MANAGED_KEY, "Value": "true"},
        {"Key": TAG_APP_KEY, "Value": app_slug(application.name)},
        {"Key": "Name", "Value": name},
    ]


def _poll(check, seconds, what, interval=5):
    deadline = time.monotonic() + seconds
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise Ec2RuntimeError(f"Timed out waiting for {what}")
        time.sleep(interval)


def secret_bindings(secrets) -> dict:
    """{secret arn: {json key: env var name}} from the ECS-style `valueFrom` entries the database
    injection builds (`<arn>:<key>::`)."""
    bindings = {}
    for entry in secrets:
        arn, key = entry["valueFrom"].removesuffix("::").rsplit(":", 1)
        bindings.setdefault(arn, {})[key] = entry["name"]
    return bindings


def _database_secret_lines(region, bindings) -> list:
    """Fetch each database secret on the instance and write it to a root-only file that only exists
    for the `docker run`, so no secret value is ever part of the command Launchpad sends."""
    lines = ["umask 077", f"trap 'rm -f {DB_ENV_FILE}' EXIT", f": > {DB_ENV_FILE}"]
    for arn, mapping in sorted(bindings.items()):
        lines.append(
            f"secret=$(aws secretsmanager get-secret-value --region {shlex.quote(region)} "
            f"--secret-id {shlex.quote(arn)} --query SecretString --output text)"
        )
        lines.append(
            f"printf '%s' \"$secret\" | python3 -c {shlex.quote(SECRET_TO_ENV)} "
            f"{shlex.quote(json.dumps(mapping, sort_keys=True))} >> {DB_ENV_FILE}"
        )
    return lines


def container_script(*, image, registry, region, port, log_group, stream, env, secrets=(), args=()) -> str:
    env_flags = " ".join(f"-e {shlex.quote(f'{k}={v}')}" for k, v in sorted(env.items()))
    bindings = secret_bindings(secrets)
    env_file_flag = f"--env-file {DB_ENV_FILE} " if bindings else ""
    return "\n".join([
        "set -eu",
        *(_database_secret_lines(region, bindings) if bindings else []),
        "cloud-init status --wait >/dev/null 2>&1 || true",
        "for i in $(seq 1 60); do systemctl is-active --quiet docker && break; sleep 3; done",
        (f"aws ecr get-login-password --region {shlex.quote(region)} | "
         f"docker login --username AWS --password-stdin {shlex.quote(registry)} >/dev/null"),
        f"docker pull {shlex.quote(image)} >/dev/null",
        "docker rm -f app >/dev/null 2>&1 || true",
        (f"docker run -d --name app --restart unless-stopped -p {PUBLIC_PORT}:{int(port)} "
         f"--log-driver awslogs --log-opt awslogs-region={shlex.quote(region)} "
         f"--log-opt awslogs-group={shlex.quote(log_group)} --log-opt awslogs-stream={shlex.quote(stream)} "
         f"{env_file_flag}{env_flags} {shlex.quote(image)}{''.join(' ' + shlex.quote(a) for a in args)} >/dev/null"),
        HEALTH_LOOP,
    ])


HEALTH_LOOP = (
    "for i in $(seq 1 45); do "
    f"if curl -s -o /dev/null --max-time 3 http://127.0.0.1:{PUBLIC_PORT}/; then echo healthy; exit 0; fi; sleep 2; done; "
    "docker logs --tail 40 app 2>&1 || true; echo 'container did not answer on its port'; exit 1"
)


class Ec2DockerRuntime:
    label = "EC2 (Docker host) compute"
    runtime_ref = "ec2"
    needs_provider_opt_in = False

    def _environment(self, application):
        environment = Environment.objects.filter(infrastructure=application.infrastructure, status="ACTIVE").first()
        if environment is None:
            raise ValueError("Infrastructure environment is not ACTIVE")
        if not environment.vpc_id or not environment.ecr_repository_url:
            raise ValueError("Environment is missing required fields: vpc_id, ecr_repository_url")
        return environment

    @staticmethod
    def _session(infrastructure):
        from aws.session import create_boto3_session

        return create_boto3_session(infrastructure)

    def build_image(self, service, application, environment) -> tuple:
        service._enforce_build_budgets(application)
        concurrency_key = service._build_concurrency_key(application)
        try:
            handle = service._start_platform_build(application)
            result = service._wait_for_platform_build(application, handle)
        finally:
            service._release_build_concurrency_slot(concurrency_key)
        record = {
            "image_tag": service._pinned_image_tag(application, result.resolved_sha),
            "resolved_sha": result.resolved_sha, "image_digest": result.image_digest,
            "build_id": handle.build_id, "build_task_id": application.build_task_id,
        }
        return handle.destination, record

    def _machine_type(self, application) -> str:
        return application.machine_size or default_machine_size(application.infrastructure.compute_type).id

    def _refs(self, application) -> dict:
        refs = application.runtime_refs
        return dict(refs) if isinstance(refs, dict) and refs.get("runtime") == self.runtime_ref else {}

    def _save_refs(self, application, refs):
        application.runtime_refs = {"runtime": self.runtime_ref, **refs}
        application.save(update_fields=["runtime_refs"])

    def _ensure_log_group(self, session, infrastructure, application, group):
        logs = session.client("logs")
        try:
            logs.create_log_group(logGroupName=group, tags={
                TAG_INFRA_KEY: str(infrastructure.id), TAG_MANAGED_KEY: "true", TAG_APP_KEY: app_slug(application.name),
            })
            logs.put_retention_policy(logGroupName=group, retentionInDays=LOG_RETENTION_DAYS)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "ResourceAlreadyExistsException":
                raise

    def _ensure_security_group(self, ec2, infrastructure, application, environment, inbound=True) -> str:
        name = f"{environment_name(environment)}-{app_slug(application.name)}-ec2"[:255]
        found = ec2.describe_security_groups(Filters=[
            {"Name": "group-name", "Values": [name]}, {"Name": "vpc-id", "Values": [environment.vpc_id]},
        ])["SecurityGroups"]
        if found:
            return found[0]["GroupId"]
        group = ec2.create_security_group(
            GroupName=name, Description=f"Launchpad app {app_slug(application.name)}: HTTP in", VpcId=environment.vpc_id,
            TagSpecifications=[{"ResourceType": "security-group", "Tags": _tags(infrastructure, application, name)}],
        )["GroupId"]
        if inbound:
            ec2.authorize_security_group_ingress(GroupId=group, IpPermissions=[{
                "IpProtocol": "tcp", "FromPort": PUBLIC_PORT, "ToPort": PUBLIC_PORT,
                "IpRanges": [{"CidrIp": "0.0.0.0/0", "Description": "App HTTP"}],
            }])
        return group

    def _client_security_group(self, ec2, environment) -> str:
        name = f"{environment_name(environment)}-app-clients"
        found = ec2.describe_security_groups(Filters=[
            {"Name": "group-name", "Values": [name]}, {"Name": "vpc-id", "Values": [environment.vpc_id]},
        ])["SecurityGroups"]
        if not found:
            raise Ec2RuntimeError(
                "This infrastructure has no database client security group yet; reprovision the infrastructure "
                "to enable managed databases"
            )
        return found[0]["GroupId"]

    def _wanted_groups(self, ec2, environment, app_group, uses_database) -> list:
        if not uses_database:
            return [app_group]
        return [app_group, self._client_security_group(ec2, environment)]

    def _describe(self, ec2, instance_id):
        try:
            reservations = ec2.describe_instances(InstanceIds=[instance_id])["Reservations"]
        except ClientError as e:
            if e.response.get("Error", {}).get("Code", "").startswith("InvalidInstanceID"):
                return None
            raise
        return reservations[0]["Instances"][0] if reservations else None

    def _launch(self, session, infrastructure, application, environment, security_groups) -> str:
        ec2 = session.client("ec2")
        name = f"{environment_name(environment)}-{app_slug(application.name)}"
        subnet = ec2.describe_subnets(Filters=[
            {"Name": "vpc-id", "Values": [environment.vpc_id]}, {"Name": "map-public-ip-on-launch", "Values": ["true"]},
        ])["Subnets"]
        if not subnet:
            raise Ec2RuntimeError("No subnet found in the infrastructure's network")
        ami = session.client("ssm").get_parameter(Name=AMI_PARAMETER)["Parameter"]["Value"]
        tags = _tags(infrastructure, application, name)
        last = None
        for _ in range(8):
            try:
                response = ec2.run_instances(
                    ImageId=ami, InstanceType=self._machine_type(application), MinCount=1, MaxCount=1,
                    IamInstanceProfile={"Name": f"{environment_name(environment)}-host"},
                    NetworkInterfaces=[{
                        "DeviceIndex": 0, "SubnetId": subnet[0]["SubnetId"], "AssociatePublicIpAddress": True,
                        "Groups": security_groups,
                    }],
                    MetadataOptions={"HttpTokens": "required", "HttpEndpoint": "enabled", "HttpPutResponseHopLimit": 1},
                    BlockDeviceMappings=[{"DeviceName": "/dev/xvda", "Ebs": {
                        "VolumeSize": 16, "VolumeType": "gp3", "Encrypted": True, "DeleteOnTermination": True,
                    }}],
                    UserData=USER_DATA,
                    TagSpecifications=[{"ResourceType": r, "Tags": tags} for r in ("instance", "volume")],
                )
                return response["Instances"][0]["InstanceId"]
            except ClientError as e:
                last = e
                if e.response.get("Error", {}).get("Message", "").find("iamInstanceProfile") == -1:
                    raise
                time.sleep(5)
        raise last

    def _wait_online(self, session, instance_id):
        ssm = session.client("ssm")

        def online():
            info = ssm.describe_instance_information(
                Filters=[{"Key": "InstanceIds", "Values": [instance_id]}])["InstanceInformationList"]
            return bool(info) and info[0].get("PingStatus") == "Online"

        _poll(online, SSM_ONLINE_SECONDS, "the instance's agent to register", interval=10)

    def _run(self, session, instance_id, script) -> str:
        ssm = session.client("ssm")
        command = ssm.send_command(
            InstanceIds=[instance_id], DocumentName="AWS-RunShellScript",
            Parameters={"commands": [script], "executionTimeout": [str(COMMAND_SECONDS)]},
            TimeoutSeconds=COMMAND_SECONDS,
        )["Command"]["CommandId"]

        def finished():
            try:
                invocation = ssm.get_command_invocation(CommandId=command, InstanceId=instance_id)
            except ClientError as e:
                if e.response.get("Error", {}).get("Code") == "InvocationDoesNotExist":
                    return None
                raise
            return invocation if invocation["Status"] in FINISHED else None

        invocation = _poll(finished, COMMAND_SECONDS + 60, "the container to start", interval=3)
        if invocation["Status"] != "Success":
            tail = (invocation.get("StandardOutputContent") or "")[-600:] + (invocation.get("StandardErrorContent") or "")[-400:]
            raise Ec2RuntimeError(f"Starting the container failed ({invocation['Status']}): {tail.strip()}")
        return invocation.get("StandardOutputContent") or ""

    def _public_url(self, ec2, instance_id) -> str:
        def dns():
            instance = self._describe(ec2, instance_id)
            return (instance or {}).get("PublicDnsName") or None

        return f"http://{_poll(dns, 120, 'the instance public address')}"

    def _start_container(self, session, application, environment, instance_id, image, group, injections):
        envs = application.envs if isinstance(application.envs, dict) else {}
        db_env, db_secrets = injections
        region = session.region_name
        registry = environment.ecr_repository_url.split("/", 1)[0]
        self._run(session, instance_id, container_script(
            image=image, registry=registry, region=region, port=application.port or PUBLIC_PORT, log_group=group,
            stream=f"app/{instance_id}", env={**{str(k): str(v) for k, v in envs.items()}, **db_env},
            secrets=db_secrets, args=runtime_command(application) or (),
        ))

    def _sync_groups(self, ec2, instance_id, current, wanted):
        have = {g["GroupId"] for g in current.get("SecurityGroups", [])}
        if have != set(wanted):
            ec2.modify_instance_attribute(InstanceId=instance_id, Groups=wanted)

    def prepare_host(self, application, environment, inbound=True) -> tuple:
        """The application's instance, running and reachable over SSM, with its log group and security
        group in place: everything before the container starts. Returns (session, instance_id, log_group,
        database injections)."""
        infrastructure = application.infrastructure
        application.status = "DEPLOYING"
        application.save(update_fields=["status"])
        session = self._session(infrastructure)
        ec2 = session.client("ec2")
        group = log_group_for(environment, application)
        self._ensure_log_group(session, infrastructure, application, group)
        refs = self._refs(application)
        refs["app_id"] = str(application.id)
        refs["log_group"] = group
        refs["security_group_id"] = self._ensure_security_group(
            ec2, infrastructure, application, environment, inbound=inbound,
        )
        self._save_refs(application, refs)
        application.log_group_name = group
        application.save(update_fields=["log_group_name"])

        instance_id = refs.get("instance_id")
        current = self._describe(ec2, instance_id) if instance_id else None
        wanted = self._machine_type(application)
        if current and (current["State"]["Name"] in ("terminated", "shutting-down") or current["InstanceType"] != wanted):
            self._terminate(ec2, instance_id)
            current = None
        injections = DeploymentDatabaseEnvMixin()._build_database_injections(application)
        if injections[0] and not settings.EC2_DATABASES_ENABLED:
            raise Ec2RuntimeError("Managed databases on EC2 (Docker host) are not enabled on this deployment yet")
        wanted_groups = self._wanted_groups(ec2, environment, refs["security_group_id"], bool(injections[0]))
        if current is None:
            instance_id = self._launch(session, infrastructure, application, environment, wanted_groups)
            refs["instance_id"] = instance_id
            self._save_refs(application, refs)
        else:
            self._sync_groups(ec2, instance_id, current, wanted_groups)
            if current["State"]["Name"] == "stopped":
                ec2.start_instances(InstanceIds=[instance_id])
        ec2.get_waiter("instance_running").wait(InstanceIds=[instance_id], WaiterConfig={"Delay": 5, "MaxAttempts": 60})
        self._wait_online(session, instance_id)
        return session, instance_id, group, injections

    def _apply(self, application, environment, image) -> str:
        session, instance_id, group, injections = self.prepare_host(application, environment)
        self._start_container(session, application, environment, instance_id, image, group, injections)
        return self._public_url(session.client("ec2"), instance_id)

    def _activate(self, application, url, instance_id):
        application.deployment_url = url
        application.service_arn = instance_id
        application.status = "ACTIVE"
        application.error_message = None
        application.save(update_fields=["deployment_url", "service_arn", "status", "error_message"])

    def deploy(self, service, application) -> str:
        record = {"image_tag": None, "resolved_sha": None, "image_digest": None, "build_id": None, "build_task_id": None}
        try:
            environment = self._environment(application)
            image, record = self.build_image(service, application, environment)
            url = self._apply(application, environment, image)
            with transaction.atomic():
                self._activate(application, url, self._refs(application)["instance_id"])
                service._record_deployment(application, status="SUCCEEDED", triggered_by="DEPLOY", **record)
            logger.info("%s application %s deployed at %s", self.label, application.name, url)
            return url
        except Exception as e:
            application.status = "FAILED"
            application.error_message = sanitize_deploy_error(e)
            application.save(update_fields=["status", "error_message"])
            if record.get("build_id"):
                service._record_deployment(application, status="FAILED", triggered_by="DEPLOY", **record)
            raise

    def rollback(self, service, application, target) -> str:
        environment = self._environment(application)
        image = image_ref(environment.ecr_repository_url, application.name, target.image_tag)
        url = self._apply(application, environment, image)
        application.alloted_cpu, application.alloted_memory, application.port = target.cpu, target.memory, target.port
        application.save(update_fields=["alloted_cpu", "alloted_memory", "port"])
        self._activate(application, url, self._refs(application)["instance_id"])
        return url

    def _instance_id(self, application) -> str:
        instance_id = self._refs(application).get("instance_id")
        if not instance_id:
            raise ValueError("Application has no EC2 instance")
        return instance_id

    def sleep(self, application) -> None:
        session = self._session(application.infrastructure)
        session.client("ec2").stop_instances(InstanceIds=[self._instance_id(application)])
        application.is_sleeping = True
        application.status = "SLEEPING"
        application.save(update_fields=["is_sleeping", "status"])

    def wake(self, application) -> None:
        from api.services.deployment_queue import DeploymentQueue

        self._instance_id(application)
        application.is_sleeping = False
        application.status = "DEPLOYING"
        application.save(update_fields=["is_sleeping", "status"])
        DeploymentQueue.enqueue_wake(application.id, application.infrastructure_id)

    def complete_wake(self, application) -> None:
        session = self._session(application.infrastructure)
        ec2 = session.client("ec2")
        instance_id = self._instance_id(application)
        ec2.get_waiter("instance_stopped").wait(InstanceIds=[instance_id], WaiterConfig={"Delay": 5, "MaxAttempts": 60})
        ec2.start_instances(InstanceIds=[instance_id])
        ec2.get_waiter("instance_running").wait(InstanceIds=[instance_id], WaiterConfig={"Delay": 5, "MaxAttempts": 60})
        self._wait_online(session, instance_id)
        self._run(session, instance_id, HEALTH_LOOP)
        self._activate(application, self._public_url(ec2, instance_id), instance_id)

    def logs(self, application, *, container, minutes):
        from api.services.runtime_logs_service import LogsResult

        environment = self._environment(application)
        group = self._refs(application).get("log_group") or log_group_for(environment, application)
        end_ms = int(time.time() * 1000)
        start_ms = end_ms - int(minutes or 60) * 60_000
        logs = self._session(application.infrastructure).client("logs")
        try:
            response = logs.filter_log_events(
                logGroupName=group, startTime=start_ms, endTime=end_ms, limit=LOG_LINES,
            )
            raw = response.get("events", [])
        except logs.exceptions.ResourceNotFoundException:
            raw = []
        events = [{"timestamp": e.get("timestamp"), "message": str(e.get("message") or "")} for e in raw]
        infra = application.infrastructure
        return LogsResult(
            events=events, next_cursor=None, container=container, compute_type=infra.compute_type,
            infra_id=infra.id, window_start_ms=start_ms, window_end_ms=end_ms, event_count=len(events),
            total_bytes=sum(len(e["message"]) for e in events), truncated=len(events) >= LOG_LINES,
        )

    def metrics(self, application, *, time_range, start, end, period):
        from api.services.app_metrics_service import (
            CALL_DEADLINE_SECONDS,
            VM_UNAVAILABLE,
            AppMetricsService,
            _budget_config,
            _build_result,
            _metric_query,
        )

        instance = [{"Name": "InstanceId", "Value": self._instance_id(application)}]
        queries = [
            _metric_query("cpu_percent", "AWS/EC2", "CPUUtilization", instance, "Average", period),
            _metric_query("network_in_bytes", "AWS/EC2", "NetworkIn", instance, "Sum", period),
            _metric_query("network_out_bytes", "AWS/EC2", "NetworkOut", instance, "Sum", period),
        ]
        deadline = time.monotonic() + CALL_DEADLINE_SECONDS
        session = self._session(application.infrastructure)
        cloudwatch = session.client("cloudwatch", config=_budget_config(deadline))
        series = AppMetricsService()._run_queries(cloudwatch, queries, start, end, deadline)
        return _build_result(
            time_range, period, application.infrastructure.compute_type, series, dict(VM_UNAVAILABLE),
        )

    def map_domain(self, application, hostname: str) -> dict:
        raise ValueError("Custom domains are not available on EC2 (Docker host) compute yet.")

    def _terminate(self, ec2, instance_id):
        try:
            ec2.terminate_instances(InstanceIds=[instance_id])
            ec2.get_waiter("instance_terminated").wait(InstanceIds=[instance_id], WaiterConfig={"Delay": 5, "MaxAttempts": 60})
        except ClientError as e:
            if not e.response.get("Error", {}).get("Code", "").startswith("InvalidInstanceID"):
                raise

    def _tagged_instance_ids(self, ec2, app_id) -> list:
        """Instances this app launched whose id never reached runtime_refs (a crash or failure between
        RunInstances and the save), found by the launchpad:app-id tag set at launch."""
        found = ec2.describe_instances(Filters=[
            {"Name": f"tag:{TAG_APP_ID_KEY}", "Values": [str(app_id)]},
            {"Name": f"tag:{TAG_MANAGED_KEY}", "Values": ["true"]},
            {"Name": "instance-state-name", "Values": LIVE_STATES},
        ])
        return [i["InstanceId"] for r in found["Reservations"] for i in r["Instances"]]

    def _delete_security_group(self, ec2, group_id):
        deadline = time.monotonic() + SG_DELETE_SECONDS
        while True:
            try:
                ec2.delete_security_group(GroupId=group_id)
                return
            except ClientError as e:
                code = e.response.get("Error", {}).get("Code")
                if code == "InvalidGroup.NotFound":
                    return
                if code != "DependencyViolation" or time.monotonic() >= deadline:
                    raise
                time.sleep(5)

    def _delete_log_group(self, session, name):
        try:
            session.client("logs").delete_log_group(logGroupName=name)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                raise

    def cleanup(self, session, refs: dict) -> None:
        """Terminate the instance(s), then the security group and log group. Idempotent. Every step runs
        even when an earlier one fails, and the failures are raised together naming what is left, so the
        job is retried and the leftovers are on record."""
        ec2 = session.client("ec2")
        failures = []

        def attempt(what, action):
            try:
                action()
            except Exception as e:
                logger.error("EC2 cleanup: could not remove %s: %s", what, e)
                failures.append(f"{what}: {e}")

        instance_ids = [refs["instance_id"]] if refs.get("instance_id") else []
        if refs.get("app_id"):
            attempt("instance lookup by tag", lambda: instance_ids.extend(
                i for i in self._tagged_instance_ids(ec2, refs["app_id"]) if i not in instance_ids))
        for instance_id in instance_ids:
            attempt(f"instance {instance_id}", lambda i=instance_id: self._terminate(ec2, i))
        if refs.get("security_group_id") and not any(f.startswith("instance") for f in failures):
            attempt(f"security group {refs['security_group_id']}",
                    lambda: self._delete_security_group(ec2, refs["security_group_id"]))
        if refs.get("log_group"):
            attempt(f"log group {refs['log_group']}", lambda: self._delete_log_group(session, refs["log_group"]))
        if failures:
            raise Ec2RuntimeError("EC2 cleanup left resources behind: " + "; ".join(failures))
