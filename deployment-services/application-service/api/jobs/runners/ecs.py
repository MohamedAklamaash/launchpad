"""ECS Fargate: a worker is an ECS service without a load balancer; a cron job is an EventBridge Scheduler
schedule that runs the app's task definition with RunTask, so it fires whether or not Launchpad is up.

Everything for one cron job lives under one exact name (`cron_resource_name`): the schedule, its schedule
group and an IAM role scoped to this app's task definition family. Delete removes those three by name.
"""
import json
import logging
import time

from api.common.naming import app_slug, ecs_log_group_for, ecs_task_family_for
from api.jobs import cron
from api.jobs.names import cron_resource_name
from api.jobs.runners.base import JobRunner
from api.jobs.types import FAILED, RUNNING, SUCCEEDED, UNKNOWN, JobRun
from aws.tags import app_tags, as_key_value_tags
from botocore.exceptions import ClientError
from shared.cloud_catalog import CRON

logger = logging.getLogger(__name__)

ROLE_READY_ATTEMPTS = 12
ROLE_READY_SECONDS = 5
MAX_DESCRIBE_TASKS = 100
MAX_EVENT_AGE_SECONDS = 3600
ECS_TASKS_SERVICE = "ecs-tasks.amazonaws.com"


def _ignore_missing(error: ClientError, *codes) -> None:
    if error.response.get("Error", {}).get("Code") not in codes:
        raise error


def schedule_refs(application, environment, session) -> dict:
    name = cron_resource_name(application)
    return {
        "schedule": name, "schedule_group": name, "role": name, "cluster_arn": environment.cluster_arn,
        "task_family": ecs_task_family_for(application), "log_group": ecs_log_group_for(application),
        "region": session.region_name,
    }


def _trust_policy(account_id) -> str:
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow", "Principal": {"Service": "scheduler.amazonaws.com"}, "Action": "sts:AssumeRole",
            "Condition": {"StringEquals": {"aws:SourceAccount": account_id}},
        }],
    })


def _run_task_policy(refs, environment, account_id) -> str:
    region = refs["region"]
    family_arn = f"arn:aws:ecs:{region}:{account_id}:task-definition/{refs['task_family']}:*"
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [
            {"Effect": "Allow", "Action": "ecs:RunTask", "Resource": family_arn,
             "Condition": {"ArnEquals": {"ecs:cluster": refs["cluster_arn"]}}},
            {"Effect": "Allow", "Action": "iam:PassRole", "Resource": environment.ecs_task_execution_role_arn,
             "Condition": {"StringLike": {"iam:PassedToService": ECS_TASKS_SERVICE}}},
            {"Effect": "Allow", "Action": "ecs:TagResource", "Resource": "*",
             "Condition": {"StringEquals": {"ecs:CreateAction": "RunTask"}}},
        ],
    })


class EcsSchedule:
    def __init__(self, session, application, environment, service):
        self.session = session
        self.application = application
        self.environment = environment
        self.service = service
        self.refs = schedule_refs(application, environment, session)
        self.scheduler = session.client("scheduler")
        self.iam = session.client("iam")

    @property
    def account_id(self) -> str:
        return self.application.infrastructure.code

    def _tags(self) -> dict:
        return app_tags(self.application.infrastructure_id, app_slug(self.application.name))

    def ensure_role(self) -> str:
        name = self.refs["role"]
        try:
            role_arn = self.iam.create_role(
                RoleName=name, AssumeRolePolicyDocument=_trust_policy(self.account_id),
                Description=f"Runs the Launchpad cron job {app_slug(self.application.name)}",
                Tags=as_key_value_tags(self._tags()),
            )["Role"]["Arn"]
        except ClientError as e:
            _ignore_missing(e, "EntityAlreadyExists")
            role_arn = self.iam.get_role(RoleName=name)["Role"]["Arn"]
        self.iam.put_role_policy(
            RoleName=name, PolicyName="run-task",
            PolicyDocument=_run_task_policy(self.refs, self.environment, self.account_id),
        )
        return role_arn

    def ensure_group(self) -> None:
        try:
            self.scheduler.create_schedule_group(
                Name=self.refs["schedule_group"], Tags=as_key_value_tags(self._tags()),
            )
        except ClientError as e:
            _ignore_missing(e, "ConflictException")

    def _target(self, role_arn) -> dict:
        subnets, groups = self.service._task_network(self.session, self.application, self.environment)
        config = self.application.job_config
        return {
            "Arn": self.refs["cluster_arn"],
            "RoleArn": role_arn,
            "RetryPolicy": {
                "MaximumRetryAttempts": int(config.get("retries", 0)),
                "MaximumEventAgeInSeconds": MAX_EVENT_AGE_SECONDS,
            },
            "EcsParameters": {
                "TaskDefinitionArn": self.application.task_definition_arn,
                "LaunchType": "FARGATE",
                "TaskCount": 1,
                "PropagateTags": "TASK_DEFINITION",
                "EnableECSManagedTags": True,
                "NetworkConfiguration": {"awsvpcConfiguration": {
                    "Subnets": subnets, "SecurityGroups": groups, "AssignPublicIp": "DISABLED",
                }},
            },
        }

    def _schedule_params(self, role_arn, enabled) -> dict:
        config = self.application.job_config
        return {
            "Name": self.refs["schedule"],
            "GroupName": self.refs["schedule_group"],
            "ScheduleExpression": cron.to_eventbridge(config["schedule"]),
            "ScheduleExpressionTimezone": config.get("timezone") or "UTC",
            "FlexibleTimeWindow": {"Mode": "OFF"},
            "State": "ENABLED" if enabled else "DISABLED",
            "Target": self._target(role_arn),
        }

    def put_schedule(self, role_arn, enabled=True, existing=False) -> None:
        params = self._schedule_params(role_arn, enabled)
        for attempt in range(ROLE_READY_ATTEMPTS):
            try:
                if existing:
                    self.scheduler.update_schedule(**params)
                    return
                try:
                    self.scheduler.create_schedule(**params)
                except ClientError as e:
                    _ignore_missing(e, "ConflictException")
                    self.scheduler.update_schedule(**params)
                return
            except ClientError as e:
                if e.response.get("Error", {}).get("Code") != "ValidationException" or attempt == ROLE_READY_ATTEMPTS - 1:
                    raise
                time.sleep(ROLE_READY_SECONDS)

    def apply(self) -> dict:
        role_arn = self.ensure_role()
        self.ensure_group()
        self.put_schedule(role_arn)
        return self.refs

    def set_enabled(self, enabled) -> None:
        role_arn = self.iam.get_role(RoleName=self.refs["role"])["Role"]["Arn"]
        self.put_schedule(role_arn, enabled=enabled, existing=True)


def remove_cron_resources(session, refs) -> None:
    """Delete one cron job's tasks, schedule, schedule group, role, task definitions and log group, by the
    exact names recorded at deploy time. Idempotent: anything already gone is skipped."""
    ecs, scheduler, iam = session.client("ecs"), session.client("scheduler"), session.client("iam")
    _stop_running_tasks(ecs, refs)
    try:
        scheduler.delete_schedule(Name=refs["schedule"], GroupName=refs["schedule_group"])
    except ClientError as e:
        _ignore_missing(e, "ResourceNotFoundException")
    try:
        scheduler.delete_schedule_group(Name=refs["schedule_group"])
    except ClientError as e:
        _ignore_missing(e, "ResourceNotFoundException")
    _delete_role(iam, refs["role"])
    _deregister_family(ecs, refs)
    try:
        session.client("logs").delete_log_group(logGroupName=refs["log_group"])
    except ClientError as e:
        _ignore_missing(e, "ResourceNotFoundException")


def _delete_role(iam, name) -> None:
    try:
        iam.delete_role_policy(RoleName=name, PolicyName="run-task")
    except ClientError as e:
        _ignore_missing(e, "NoSuchEntity")
    try:
        iam.delete_role(RoleName=name)
    except ClientError as e:
        _ignore_missing(e, "NoSuchEntity")


def _stop_running_tasks(ecs, refs) -> None:
    arns = ecs.list_tasks(cluster=refs["cluster_arn"], family=refs["task_family"], desiredStatus="RUNNING")
    for arn in arns.get("taskArns", []):
        try:
            ecs.stop_task(cluster=refs["cluster_arn"], task=arn, reason="Cron job deleted from Launchpad")
        except ClientError as e:
            _ignore_missing(e, "InvalidParameterException")


def _deregister_family(ecs, refs) -> None:
    listing = ecs.list_task_definitions(familyPrefix=refs["task_family"], status="ACTIVE")
    for arn in listing.get("taskDefinitionArns", []):
        if arn.rsplit("/", 1)[-1].rsplit(":", 1)[0] != refs["task_family"]:
            continue
        try:
            ecs.deregister_task_definition(taskDefinition=arn)
        except ClientError as e:
            _ignore_missing(e, "ClientException")


def _task_run(task) -> JobRun:
    exit_code = next(
        (c.get("exitCode") for c in task.get("containers", []) if c.get("exitCode") is not None), None,
    )
    started, stopped = task.get("startedAt") or task.get("createdAt"), task.get("stoppedAt")
    if task.get("lastStatus") != "STOPPED":
        return JobRun(started, None, None, RUNNING)
    if exit_code is None:
        return JobRun(started, stopped, None, FAILED if task.get("stopCode") else UNKNOWN)
    return JobRun(started, stopped, exit_code, SUCCEEDED if exit_code == 0 else FAILED)


class EcsJobRunner(JobRunner):
    label = "ECS Fargate"
    records_history = True

    def deploy(self, service, application, image) -> None:
        environment = service._validate_infrastructure(application)
        session = service._create_aws_session(application.infrastructure)
        application.task_definition_arn = service._create_task_definition(
            session, application, environment, resolved_sha=image.resolved_sha, image_tag=image.tag,
            image_digest=image.digest,
        )
        application.status = "DEPLOYING"
        application.save(update_fields=["task_definition_arn", "status"])
        service._abort_if_exited(application)
        if application.kind == CRON:
            self._apply_schedule(service, session, application, environment)
        else:
            self._apply_worker(service, session, application, environment)

    def _apply_schedule(self, service, session, application, environment) -> None:
        refs = EcsSchedule(session, application, environment, service).apply()
        application.job_state = {**(application.job_state or {}), "refs": refs}
        application.save(update_fields=["job_state"])

    def _apply_worker(self, service, session, application, environment) -> None:
        application.service_arn = service._create_ecs_service(session, application, environment)
        application.desired_count = 1
        application.save(update_fields=["service_arn", "desired_count"])
        service._wait_for_service_stable_with_refresh(
            application.infrastructure, environment.cluster_arn, f"{app_slug(application.name)}-service",
            expected_task_definition_arn=application.task_definition_arn,
        )

    def _context(self, application):
        from api.models import Environment
        from api.services.application_deployment_service import (
            ApplicationDeploymentService,
        )

        service = ApplicationDeploymentService()
        environment = Environment.objects.filter(infrastructure=application.infrastructure).first()
        return service, service._create_aws_session(application.infrastructure), environment

    def sleep(self, application) -> int | None:
        service, session, environment = self._context(application)
        if application.kind == CRON:
            EcsSchedule(session, application, environment, service).set_enabled(False)
            return None
        ecs = session.client("ecs")
        found = ecs.describe_services(cluster=environment.cluster_arn, services=[application.service_arn])["services"]
        if not found:
            raise ValueError("ECS service not found")
        ecs.update_service(cluster=environment.cluster_arn, service=application.service_arn, desiredCount=0)
        return found[0]["desiredCount"]

    def wake(self, application) -> None:
        service, session, environment = self._context(application)
        if application.kind == CRON:
            EcsSchedule(session, application, environment, service).set_enabled(True)
            return
        count = application.desired_count if application.desired_count > 0 else 1
        session.client("ecs").update_service(
            cluster=environment.cluster_arn, service=application.service_arn, desiredCount=count,
        )

    def runs(self, application, limit) -> list:
        refs = (application.job_state or {}).get("refs")
        if not refs:
            return []
        _, session, _ = self._context(application)
        ecs = session.client("ecs")
        arns = []
        for status in ("RUNNING", "STOPPED"):
            listing = ecs.list_tasks(
                cluster=refs["cluster_arn"], family=refs["task_family"], desiredStatus=status,
                maxResults=MAX_DESCRIBE_TASKS,
            )
            arns.extend(listing.get("taskArns", []))
        if not arns:
            return []
        tasks = ecs.describe_tasks(cluster=refs["cluster_arn"], tasks=arns[:MAX_DESCRIBE_TASKS])["tasks"]
        runs = sorted((_task_run(t) for t in tasks), key=lambda r: r.started_at or r.finished_at, reverse=True)
        return runs[:limit]

    def worker_running(self, application) -> bool | None:
        if application.kind == CRON or not application.service_arn:
            return None
        _, session, environment = self._context(application)
        found = session.client("ecs").describe_services(
            cluster=environment.cluster_arn, services=[application.service_arn],
        )["services"]
        return bool(found) and found[0].get("runningCount", 0) > 0
