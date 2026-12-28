"""Real run (lp-real-e2e, account with an SCP that allows only us-east-2): the database pre-check
simulated rds:CreateDBInstance etc. without aws:RequestedRegion, the SCP's StringNotEquals matched the
absent key and every action came back explicitDeny (even ecs:CreateService, which the deploy had just
used), so no database could ever be created behind a region SCP."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


@pytest.fixture
def iam(monkeypatch):
    from api.cloud_providers.aws import iam_precheck

    client = MagicMock()
    client.simulate_principal_policy.return_value = {"EvaluationResults": [
        {"EvalActionName": a, "EvalDecision": "allowed"} for a in iam_precheck._CREATE_ACTIONS_BY_ENGINE["postgres"]
    ]}
    monkeypatch.setattr(iam_precheck, "authenticate_infrastructure", lambda infra: {
        "aws_access_key_id": "k", "aws_secret_access_key": "s", "aws_session_token": "t"})
    monkeypatch.setattr(iam_precheck.boto3, "client", lambda *a, **k: client)
    monkeypatch.setattr(iam_precheck, "app_config", SimpleNamespace(mode="prod"))
    return client


def test_simulation_carries_the_requested_region(iam):
    from api.cloud_providers.aws.iam_precheck import precheck_database_create

    precheck_database_create(SimpleNamespace(code="123456789012", region="us-east-2"), "postgres")

    kwargs = iam.simulate_principal_policy.call_args.kwargs
    assert kwargs["PolicySourceArn"] == "arn:aws:iam::123456789012:role/LaunchpadDeploymentRole"
    assert kwargs["ContextEntries"] == [
        {"ContextKeyName": "aws:RequestedRegion", "ContextKeyValues": ["us-east-2"], "ContextKeyType": "string"}
    ]


def test_no_region_means_no_context_entry(iam):
    from api.cloud_providers.aws.iam_precheck import precheck_database_create

    precheck_database_create(SimpleNamespace(code="123456789012", region=None), "postgres")
    assert iam.simulate_principal_policy.call_args.kwargs["ContextEntries"] == []


def test_denied_actions_still_raise(iam):
    from api.cloud_providers.aws.iam_precheck import (
        PolicyRefreshRequired,
        precheck_database_create,
    )

    iam.simulate_principal_policy.return_value = {"EvaluationResults": [
        {"EvalActionName": "rds:CreateDBInstance", "EvalDecision": "explicitDeny"},
        {"EvalActionName": "secretsmanager:CreateSecret", "EvalDecision": "allowed"},
    ]}
    with pytest.raises(PolicyRefreshRequired) as e:
        precheck_database_create(SimpleNamespace(code="123456789012", region="us-east-2"), "postgres")
    assert e.value.denied_actions == ["rds:CreateDBInstance"]
