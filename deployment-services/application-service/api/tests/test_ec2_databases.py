"""Managed databases on the EC2 (Docker host) runtime, mock-verified: the AWS session is faked, the
Database and Application rows are real. Pins how an app gets its database (env vars plus a secret fetched
on the instance), that only apps with a database hold the database client security group, and that
redeploy and rollback keep working. The real run is not done: docs/EC2_DATABASES.md."""
import json
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from api.runtimes.ec2 import (
    Ec2DockerRuntime,
    Ec2RuntimeError,
    container_script,
    secret_bindings,
)

REPO = "123456789012.dkr.ecr.us-east-2.amazonaws.com/infra-0193a6f2-abcd1234-repo"
SECRET_ARN = "arn:aws:secretsmanager:us-east-2:123456789012:secret:rds!db-1234-AbCdEf"
CLIENT_SG = "sg-clients"
APP_SG = "sg-app"
PASSWORD = "p@ss'w0rd-should-never-be-in-the-command"


class FakeAws:
    def __init__(self, *, client_group=True, instance=None):
        self.commands = []
        self.run_instances_kwargs = None
        self.instance = instance
        self.client_group = client_group
        self.ec2 = MagicMock()
        self.ec2.describe_security_groups.side_effect = self._security_groups
        self.ec2.create_security_group.return_value = {"GroupId": APP_SG}
        self.ec2.describe_subnets.return_value = {"Subnets": [{"SubnetId": "subnet-public"}]}
        self.ec2.describe_instances.side_effect = self._instances
        self.ec2.run_instances.side_effect = self._run_instances
        self.ssm = MagicMock()
        self.ssm.get_parameter.return_value = {"Parameter": {"Value": "ami-1"}}
        self.ssm.describe_instance_information.return_value = {"InstanceInformationList": [{"PingStatus": "Online"}]}
        self.ssm.send_command.side_effect = self._send_command
        self.ssm.get_command_invocation.return_value = {"Status": "Success", "StandardOutputContent": "healthy"}
        self.session = MagicMock(region_name="us-east-2")
        self.session.client.side_effect = lambda name: {"ec2": self.ec2, "ssm": self.ssm, "logs": MagicMock()}[name]

    def _security_groups(self, Filters):
        name = Filters[0]["Values"][0]
        if name.endswith("-app-clients"):
            return {"SecurityGroups": [{"GroupId": CLIENT_SG}] if self.client_group else []}
        return {"SecurityGroups": []}

    def _run_instances(self, **kwargs):
        self.run_instances_kwargs = kwargs
        self.instance = {
            "InstanceId": "i-1", "State": {"Name": "running"}, "InstanceType": "t3.small",
            "PublicDnsName": "ec2-1-2-3-4.us-east-2.compute.amazonaws.com",
            "SecurityGroups": [{"GroupId": g} for g in kwargs["NetworkInterfaces"][0]["Groups"]],
        }
        return {"Instances": [{"InstanceId": "i-1"}]}

    def _instances(self, InstanceIds):
        if self.instance is None:
            raise ClientError({"Error": {"Code": "InvalidInstanceID.NotFound", "Message": "x"}}, "DescribeInstances")
        return {"Reservations": [{"Instances": [self.instance]}]}

    def _send_command(self, **kwargs):
        self.commands.append(kwargs["Parameters"]["commands"][0])
        return {"Command": {"CommandId": "c-1"}}


@pytest.fixture
def stack(schema_db, monkeypatch, settings):
    settings.EC2_DATABASES_ENABLED = True
    from api.models.application import Application
    from api.models.database import Database
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@example.com", user_name="t")
    infra = Infrastructure.objects.create(
        id=uuid.uuid4(), user=user, name="i", cloud_provider="aws", compute_type="ec2",
    )
    env = Environment.objects.create(
        id=uuid.uuid4(), infrastructure=infra, status="ACTIVE", vpc_id="vpc-1", ecr_repository_url=REPO,
    )
    database = Database.objects.create(
        id=uuid.uuid4(), environment=env, name="orders-db", engine="postgres", status="ACTIVE",
        host="orders-db.abc.us-east-2.rds.amazonaws.com", port=5432, secret_arn=SECRET_ARN,
    )

    def make_app(attached):
        return Application.objects.create(
            id=uuid.uuid4(), user=user, infrastructure=infra, name="shop", envs={"GREETING": "hi"}, port=8080,
            project_remote_url="https://github.com/x/y", project_branch="main", project_commit_hash="",
            attached_database_ids=[str(database.id)] if attached else [],
        )

    monkeypatch.setattr("api.runtimes.ec2.time.sleep", lambda s: None)
    return SimpleNamespace(env=env, make_app=make_app, database=database)


def _deploy(stack, aws, application):
    runtime = Ec2DockerRuntime()
    runtime._session = lambda infrastructure: aws.session
    return runtime._apply(application, stack.env, f"{REPO}:tag")


@pytest.mark.django_db
def test_an_app_with_a_database_gets_the_client_group_env_and_a_secret_fetched_on_the_instance(stack):
    aws = FakeAws()
    _deploy(stack, aws, stack.make_app(attached=True))

    assert aws.run_instances_kwargs["NetworkInterfaces"][0]["Groups"] == [APP_SG, CLIENT_SG]
    assert aws.run_instances_kwargs["NetworkInterfaces"][0]["SubnetId"] == "subnet-public"
    filters = aws.ec2.describe_subnets.call_args.kwargs["Filters"]
    assert {"Name": "map-public-ip-on-launch", "Values": ["true"]} in filters

    script = aws.commands[-1]
    assert "-e ORDERS_DB_HOST=orders-db.abc.us-east-2.rds.amazonaws.com" in script
    assert "-e ORDERS_DB_PORT=5432" in script and "-e ORDERS_DB_DB=orders_db" in script
    assert "-e GREETING=hi" in script
    assert f"aws secretsmanager get-secret-value --region us-east-2 --secret-id '{SECRET_ARN}'" in script
    assert "--env-file /run/launchpad-app.env" in script
    assert json.dumps({"password": "ORDERS_DB_PASSWORD", "username": "ORDERS_DB_USERNAME"}) in script
    assert "trap 'rm -f /run/launchpad-app.env' EXIT" in script
    assert "umask 077" in script


@pytest.mark.django_db
def test_a_deploy_with_a_database_is_refused_while_the_flag_is_off(stack, settings):
    settings.EC2_DATABASES_ENABLED = False
    aws = FakeAws()
    with pytest.raises(Ec2RuntimeError, match="not enabled"):
        _deploy(stack, aws, stack.make_app(attached=True))
    aws.ec2.run_instances.assert_not_called()


@pytest.mark.django_db
def test_an_app_without_a_database_never_holds_the_client_group(stack):
    aws = FakeAws(client_group=False)
    _deploy(stack, aws, stack.make_app(attached=False))

    assert aws.run_instances_kwargs["NetworkInterfaces"][0]["Groups"] == [APP_SG]
    assert "secretsmanager" not in aws.commands[-1] and "--env-file" not in aws.commands[-1]


@pytest.mark.django_db
def test_redeploy_attaches_the_client_group_to_the_running_instance_and_keeps_the_database_env(stack):
    aws = FakeAws()
    application = stack.make_app(attached=False)
    _deploy(stack, aws, application)
    assert aws.instance["SecurityGroups"] == [{"GroupId": APP_SG}]

    application.attached_database_ids = [str(stack.database.id)]
    application.save(update_fields=["attached_database_ids"])
    _deploy(stack, aws, application)

    aws.ec2.modify_instance_attribute.assert_called_once_with(InstanceId="i-1", Groups=[APP_SG, CLIENT_SG])
    aws.ec2.run_instances.assert_called_once()
    assert "ORDERS_DB_HOST" in aws.commands[-1]


@pytest.mark.django_db
def test_redeploy_detaches_the_client_group_when_the_database_is_detached(stack):
    aws = FakeAws()
    application = stack.make_app(attached=True)
    _deploy(stack, aws, application)

    application.attached_database_ids = []
    application.save(update_fields=["attached_database_ids"])
    _deploy(stack, aws, application)

    aws.ec2.modify_instance_attribute.assert_called_once_with(InstanceId="i-1", Groups=[APP_SG])
    assert "secretsmanager" not in aws.commands[-1]


@pytest.mark.django_db
def test_rollback_reinjects_the_database(stack, monkeypatch):
    aws = FakeAws()
    application = stack.make_app(attached=True)
    runtime = Ec2DockerRuntime()
    runtime._session = lambda infrastructure: aws.session
    monkeypatch.setattr(runtime, "_environment", lambda app: stack.env)
    target = SimpleNamespace(image_tag="old", cpu=1, memory=1, port=8080)

    runtime.rollback(None, application, target)

    script = aws.commands[-1]
    assert f"docker pull {REPO}:old" in script
    assert "ORDERS_DB_HOST" in script and "--env-file /run/launchpad-app.env" in script


@pytest.mark.django_db
def test_an_infrastructure_without_the_client_group_asks_for_a_reprovision(stack):
    aws = FakeAws(client_group=False)
    with pytest.raises(Ec2RuntimeError, match="reprovision"):
        _deploy(stack, aws, stack.make_app(attached=True))
    aws.ec2.run_instances.assert_not_called()


def test_the_command_sent_to_the_instance_never_carries_a_secret_value():
    script = container_script(
        image="i", registry="r", region="us-east-2", port=80, log_group="g", stream="s", env={},
        secrets=[
            {"name": "DB_USERNAME", "valueFrom": f"{SECRET_ARN}:username::"},
            {"name": "DB_PASSWORD", "valueFrom": f"{SECRET_ARN}:password::"},
        ],
    )
    assert PASSWORD not in script
    assert script.count("get-secret-value") == 1


def test_secret_bindings_group_keys_by_secret():
    other = "arn:aws:secretsmanager:us-east-2:123456789012:secret:other"
    bindings = secret_bindings([
        {"name": "A_USERNAME", "valueFrom": f"{SECRET_ARN}:username::"},
        {"name": "A_PASSWORD", "valueFrom": f"{SECRET_ARN}:password::"},
        {"name": "B_AUTH_TOKEN", "valueFrom": f"{other}:auth_token::"},
    ])
    assert bindings == {
        SECRET_ARN: {"username": "A_USERNAME", "password": "A_PASSWORD"},
        other: {"auth_token": "B_AUTH_TOKEN"},
    }


def _run_secret_to_env(secret: dict):
    import subprocess
    import sys

    from api.runtimes.ec2 import SECRET_TO_ENV

    mapping = json.dumps({"username": "A_USERNAME", "password": "A_PASSWORD"})
    return subprocess.run(
        [sys.executable, "-c", SECRET_TO_ENV, mapping], input=json.dumps(secret), capture_output=True, text=True, check=False,
    )


def test_the_instance_side_snippet_writes_one_env_line_per_key():
    done = _run_secret_to_env({"username": "lp_admin", "password": PASSWORD, "engine": "postgres"})
    assert done.returncode == 0
    assert done.stdout.splitlines() == ["A_USERNAME=lp_admin", f"A_PASSWORD={PASSWORD}"]


def test_the_instance_side_snippet_refuses_a_value_that_would_split_an_env_file_line():
    done = _run_secret_to_env({"username": "lp_admin", "password": "a\nINJECTED=1"})
    assert done.returncode != 0 and "INJECTED" not in done.stdout
