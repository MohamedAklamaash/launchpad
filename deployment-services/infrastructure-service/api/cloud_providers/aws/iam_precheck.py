import logging

import boto3
from api.cloud_providers.aws.authenticate import authenticate_infrastructure
from api.common.envs.application import app_config
from botocore.config import Config
from shared.mode import is_dev_mode

logger = logging.getLogger(__name__)

_CREATE_ACTIONS_BY_ENGINE = {
    "postgres": ["rds:CreateDBInstance", "rds:CreateDBSubnetGroup", "secretsmanager:CreateSecret"],
    "mysql": ["rds:CreateDBInstance", "rds:CreateDBSubnetGroup", "secretsmanager:CreateSecret"],
    "redis": ["elasticache:CreateReplicationGroup", "elasticache:CreateCacheSubnetGroup", "secretsmanager:CreateSecret"],
    "docdb": ["rds:CreateDBCluster", "rds:CreateDBInstance", "secretsmanager:CreateSecret"],
}


def simulation_context(infra) -> list[dict]:
    """Condition keys the real request will carry. Without aws:RequestedRegion an organization SCP
    that allows only some regions (StringNotEquals on that key) evaluates as an explicit deny for
    every action in the simulation, although the real call in the infrastructure's region succeeds."""
    region = str(getattr(infra, "region", "") or "").strip()
    if not region:
        return []
    return [{"ContextKeyName": "aws:RequestedRegion", "ContextKeyValues": [region], "ContextKeyType": "string"}]


class PolicyRefreshRequired(Exception):
    def __init__(self, denied_actions: list[str]):
        self.denied_actions = denied_actions
        super().__init__(f"Denied actions: {', '.join(denied_actions)}")


def precheck_database_create(infra, engine: str) -> None:
    if is_dev_mode(app_config.mode):
        logger.warning("MOCK IAM precheck skipped in dev mode", extra={"is_mock": True})
        return

    actions = _CREATE_ACTIONS_BY_ENGINE[engine]
    account_id = infra.code

    credentials = authenticate_infrastructure(infra)

    iam = boto3.client(
        "iam",
        aws_access_key_id=credentials["aws_access_key_id"],
        aws_secret_access_key=credentials["aws_secret_access_key"],
        aws_session_token=credentials.get("aws_session_token"),
        config=Config(connect_timeout=5, read_timeout=8, retries={"max_attempts": 2}),
    )

    role_arn = f"arn:aws:iam::{account_id}:role/LaunchpadDeploymentRole"
    response = iam.simulate_principal_policy(
        PolicySourceArn=role_arn, ActionNames=actions, ContextEntries=simulation_context(infra),
    )

    denied = [
        result["EvalActionName"]
        for result in response.get("EvaluationResults", [])
        if result.get("EvalDecision") != "allowed"
    ]
    if denied:
        raise PolicyRefreshRequired(denied)
