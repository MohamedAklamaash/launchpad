"""Real run (lp-real-e2e): deleting an app on a bring-your-own Kubernetes cluster left every object in
the customer's namespace because the cleanup job opened an AWS session first and PlatformAwsNotConfigured
sent the job to the DLQ three times. Cleanup takes its session the way the deployer does: none for a
cluster Launchpad reaches without AWS."""
from types import SimpleNamespace


def test_byo_cleanup_needs_no_aws_session(monkeypatch):
    from api.management.commands import run_worker

    calls = []
    monkeypatch.setattr("aws.session.create_boto3_session", lambda infra, config=None: calls.append(infra) or "session")
    byo = SimpleNamespace(cloud_provider="byo", compute_type="byo_k8s", is_mock=False, code="lab",
                          provider_identity={"connect_mode": "agent", "namespace": "launchpad"})

    assert run_worker.cleanup_session(byo) is None
    assert calls == []


def test_aws_cleanup_still_gets_its_session(monkeypatch):
    from api.management.commands import run_worker

    monkeypatch.setattr("aws.session.create_boto3_session", lambda infra, config=None: "session")
    aws = SimpleNamespace(cloud_provider="aws", compute_type="ecs_fargate", is_mock=False, code="123456789012",
                          provider_identity={"trust_mode": "web_identity"})

    assert run_worker.cleanup_session(aws) == "session"
