"""Nuke infrastructure: typed-name confirmation, ownership, 409 on an in-flight run,
step ordering/idempotent resume, the last-infra-vs-shared decision for the deployment
role/state backend, database snapshot cleanup, verify->leftovers->failed, AccessDenied
mapping to policy_refresh_required, and mock mode."""
import uuid
from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate


@pytest.fixture(autouse=True)
def _stub_infra_queue(monkeypatch):
    fake = MagicMock()
    monkeypatch.setattr("api.services.nuke_service.InfraQueue", fake)
    return fake


@pytest.fixture
def factory():
    return APIRequestFactory()


@pytest.fixture
def make_user(db):
    from api.models.user import User

    def _make():
        return User.objects.create(
            id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@example.com", user_name="t", role="super_admin",
        )
    return _make


@pytest.fixture
def make_infra_env(db, make_user):
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure

    def _make(*, owner=None, env_status="ACTIVE", is_mock=False, name=None):
        owner = owner or make_user()
        infra = Infrastructure.objects.create(
            user=owner, name=name or f"infra-{uuid.uuid4()}", cloud_provider="aws",
            max_cpu=1024, max_memory=512, code="123456789012",
            metadata={"aws_region": "us-east-1"}, is_mock=is_mock, is_cloud_authenticated=True,
        )
        env = Environment.objects.create(infrastructure=infra, status=env_status, vpc_id="vpc-abc123")
        return owner, infra, env
    return _make


def _start(factory, user, infra_id, confirm_name):
    from api.views.nuke import infrastructure_nuke

    request = factory.post(f"/api/v1/infrastructures/{infra_id}/nuke/", {"confirm_name": confirm_name}, format="json")
    force_authenticate(request, user=user)
    return infrastructure_nuke(request, infra_id=infra_id)


def _status(factory, user, infra_id):
    from api.views.nuke import infrastructure_nuke

    request = factory.get(f"/api/v1/infrastructures/{infra_id}/nuke/")
    force_authenticate(request, user=user)
    return infrastructure_nuke(request, infra_id=infra_id)


# ── start_nuke: typed-name, ownership, conflicts ────────────────────────────────

def test_start_rejects_mismatched_confirm_name(factory, make_infra_env):
    owner, infra, _env = make_infra_env(name="prod-infra")
    resp = _start(factory, owner, str(infra.id), "wrong-name")
    assert resp.status_code == 409
    assert "confirm_name" in resp.data["error"]


def test_start_rejects_invited_non_owner(factory, make_infra_env, make_user):
    """An invited (view-only) member can see the infra (so get_by_id resolves it) but
    isn't its owner — 403, not 404. A wholly unrelated user gets 404 instead (repo
    scoping never resolves the row), matching the existing DELETE endpoint's behavior."""
    _owner, infra, _env = make_infra_env(name="prod-infra")
    other = make_user()
    infra.invited_users.add(other)
    resp = _start(factory, other, str(infra.id), "prod-infra")
    assert resp.status_code == 403


def test_start_returns_404_for_an_unrelated_user(factory, make_infra_env, make_user):
    _owner, infra, _env = make_infra_env(name="prod-infra")
    other = make_user()
    resp = _start(factory, other, str(infra.id), "prod-infra")
    assert resp.status_code == 404


def test_start_succeeds_for_owner_with_matching_name(factory, make_infra_env):
    owner, infra, _env = make_infra_env(name="prod-infra")
    resp = _start(factory, owner, str(infra.id), "prod-infra")
    assert resp.status_code == 202
    assert resp.data["status"] == "PENDING"
    assert [s["key"] for s in resp.data["steps"]] == [
        "apps", "custom_domains", "databases", "terraform_teardown", "leftovers", "sweep", "state_backend",
        "verify", "deployment_role",
    ]


def test_start_returns_404_for_unknown_infra(factory, make_user):
    resp = _start(factory, make_user(), str(uuid.uuid4()), "anything")
    assert resp.status_code == 404


def test_start_409s_while_an_operation_is_in_flight(factory, make_infra_env):
    owner, infra, _env = make_infra_env(name="prod-infra", env_status="PROVISIONING")
    resp = _start(factory, owner, str(infra.id), "prod-infra")
    assert resp.status_code == 409


def test_start_409s_when_already_running(factory, make_infra_env):
    from api.models.nuke_run import NukeRun, initial_steps

    owner, infra, _env = make_infra_env(name="prod-infra")
    NukeRun.objects.create(
        infrastructure_id=infra.id, infrastructure_name=infra.name, user_id=owner.id,
        confirm_name="prod-infra", status="RUNNING", steps=initial_steps(),
    )
    resp = _start(factory, owner, str(infra.id), "prod-infra")
    assert resp.status_code == 409


def test_start_resumes_a_failed_run_instead_of_creating_a_new_one(factory, make_infra_env):
    """A real failed nuke run parks Environment at ERROR (see
    nuke_worker._park_environment_error), not DESTROYING — this reproduces that state
    directly rather than the unrealistic ACTIVE a failed run never actually leaves
    behind."""
    from api.models.nuke_run import NukeRun, initial_steps

    owner, infra, _env = make_infra_env(name="prod-infra", env_status="ERROR")
    steps = initial_steps()
    steps[0]["status"] = "success"
    steps[0]["detail"] = {"deleted_count": 2}
    run = NukeRun.objects.create(
        infrastructure_id=infra.id, infrastructure_name=infra.name, user_id=owner.id,
        confirm_name="prod-infra", status="FAILED", steps=steps, leftovers=[{"type": "x", "id": "y", "reason": "z"}],
    )
    resp = _start(factory, owner, str(infra.id), "prod-infra")
    assert resp.status_code == 202
    assert NukeRun.objects.filter(infrastructure_id=infra.id).count() == 1
    resumed = NukeRun.objects.get(id=run.id)
    assert resumed.status == "PENDING"
    assert resumed.leftovers == []

    assert resumed.steps[0]["status"] == "success"  # apps step's prior success is preserved


def test_start_rejects_exited_infrastructure(factory, make_infra_env):
    from django.utils import timezone

    owner, infra, _env = make_infra_env(name="prod-infra")
    infra.exited_at = timezone.now()
    infra.save(update_fields=["exited_at"])
    resp = _start(factory, owner, str(infra.id), "prod-infra")
    assert resp.status_code == 409


# ── status endpoint ──────────────────────────────────────────────────────────────

def test_status_answers_after_infrastructure_row_is_deleted(factory, make_infra_env):
    from api.models.nuke_run import NukeRun, initial_steps

    owner, infra, _env = make_infra_env(name="prod-infra")
    infra_id = infra.id
    NukeRun.objects.create(
        infrastructure_id=infra_id, infrastructure_name="prod-infra", user_id=owner.id,
        confirm_name="prod-infra", status="COMPLETED", steps=initial_steps(),
    )
    infra.delete()

    resp = _status(factory, owner, str(infra_id))
    assert resp.status_code == 200
    assert resp.data["status"] == "COMPLETED"


def test_status_denies_a_different_user_after_the_infra_row_is_gone(factory, make_infra_env, make_user):
    from api.models.nuke_run import NukeRun, initial_steps

    owner, infra, _env = make_infra_env(name="prod-infra")
    infra_id = infra.id
    NukeRun.objects.create(
        infrastructure_id=infra_id, infrastructure_name="prod-infra", user_id=owner.id,
        confirm_name="prod-infra", status="COMPLETED", steps=initial_steps(),
    )
    infra.delete()

    other = make_user()
    resp = _status(factory, other, str(infra_id))
    assert resp.status_code == 404


# ── worker: step ordering + idempotent resume ───────────────────────────────────

@pytest.fixture
def make_nuke_run(db, make_infra_env):
    from api.models.nuke_run import NukeRun, initial_steps

    def _make(**kwargs):
        owner, infra, env = make_infra_env(**kwargs)
        run = NukeRun.objects.create(
            infrastructure_id=infra.id, infrastructure_name=infra.name, user_id=owner.id,
            confirm_name=infra.name, status="PENDING", steps=initial_steps(),
        )
        return owner, infra, env, run
    return _make


def _patch_all_steps_success(monkeypatch, calls):
    import api.services.nuke_worker as nw

    def _record(name, retval=None):
        def _fn(ctx):
            calls.append(name)
            return retval or {}
        return _fn

    monkeypatch.setattr(nw._NukeContext, "step_apps", lambda self: _record("apps")(self))
    monkeypatch.setattr(nw._NukeContext, "step_databases", lambda self: _record("databases")(self))
    monkeypatch.setattr(nw._NukeContext, "step_terraform_teardown", lambda self: _record("terraform_teardown")(self))
    monkeypatch.setattr(nw._NukeContext, "step_leftovers", lambda self: _record("leftovers")(self))
    monkeypatch.setattr(nw._NukeContext, "step_sweep", lambda self: _record("sweep")(self))
    monkeypatch.setattr(nw._NukeContext, "step_state_backend", lambda self: _record("state_backend")(self))
    monkeypatch.setattr(nw._NukeContext, "step_verify", lambda self: _record("verify")(self))
    monkeypatch.setattr(nw._NukeContext, "step_deployment_role", lambda self: _record("deployment_role")(self))


def test_worker_runs_steps_in_order_and_completes(make_nuke_run, monkeypatch):
    from api.models.infrastructure import Infrastructure
    from api.models.nuke_run import NukeRun
    from api.services.nuke_worker import NukeWorker

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    calls = []
    _patch_all_steps_success(monkeypatch, calls)
    with patch("api.services.nuke_worker.NotificationService"):
        NukeWorker.run(str(infra.id))

    assert calls == [
        "apps", "databases", "terraform_teardown", "leftovers", "sweep", "state_backend", "verify", "deployment_role",
    ]
    run.refresh_from_db()
    assert run.status == "COMPLETED"
    assert all(s["status"] == "success" for s in run.steps)
    assert not Infrastructure.objects.filter(id=infra.id).exists()
    assert NukeRun.objects.filter(id=run.id).exists()  # survives the infra row's deletion


def test_worker_refuses_to_delete_rows_while_platform_dns_is_still_live(make_nuke_run, monkeypatch):
    """Mirrors run_worker.py's run_destroy: live platform DNS state is the point past
    which the Infrastructure row must not be deleted, or a Route53 record could be left
    pointing at nothing."""
    from api.models.infrastructure import Infrastructure
    from api.services.nuke_worker import NukeWorker

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    calls = []
    _patch_all_steps_success(monkeypatch, calls)

    with patch("api.services.platform_dns.teardown.has_live_dns_state", return_value=True), \
         patch("api.services.nuke_worker.NotificationService") as notify:
        NukeWorker.run(str(infra.id))

    run.refresh_from_db()
    assert run.status == "FAILED"
    assert any(l["type"] == "platform_dns" for l in run.leftovers)
    assert Infrastructure.objects.filter(id=infra.id).exists()
    notify.send_destroy_failure.assert_called_once()


def test_worker_resume_skips_only_the_resumable_steps(make_nuke_run, monkeypatch):
    """apps/databases/terraform_teardown are skipped once already "success".
    leftovers/state_backend/verify/deployment_role always re-run, even if a prior attempt already
    marked them "success" — the last-infra decision and the leftover scan must reflect
    the account's current state on every attempt, not the first one."""
    from api.models.nuke_run import NukeRun
    from api.services.nuke_worker import NukeWorker

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    run.set_step("apps", "success", {"deleted_count": 1})
    run.set_step("databases", "success", {"snapshots_deleted": []})
    run.set_step("terraform_teardown", "success", {"status": "DESTROYED"})
    run.set_step("leftovers", "success", {})
    run.set_step("state_backend", "success", {"action": "kept"})  # must still re-run
    run.save(update_fields=["steps"])

    calls = []
    _patch_all_steps_success(monkeypatch, calls)
    with patch("api.services.nuke_worker.NotificationService"):
        NukeWorker.run(str(infra.id))

    # leftovers re-runs too (real AWS, e2e-ecs): it sweeps what terraform destroy itself
    # leaves (a final snapshot), so a retry must not skip it.
    assert calls == ["leftovers", "sweep", "state_backend", "verify", "deployment_role"]
    assert NukeRun.objects.get(id=run.id).status == "COMPLETED"


def test_worker_failed_step_stops_the_run_and_notifies_failure(make_nuke_run, monkeypatch):
    import api.services.nuke_worker as nw
    from api.services.nuke_worker import NukeWorker

    _owner, infra, env, run = make_nuke_run(name="prod-infra", env_status="DESTROYING")
    calls = []
    _patch_all_steps_success(monkeypatch, calls)

    def _boom(self):
        calls.append("databases")
        raise RuntimeError("rds is angry")
    monkeypatch.setattr(nw._NukeContext, "step_databases", _boom)

    with patch("api.services.nuke_worker.NotificationService") as notify:
        NukeWorker.run(str(infra.id))

    assert calls == ["apps", "databases"]  # never reaches terraform_teardown
    run.refresh_from_db()
    assert run.status == "FAILED"
    assert run.step("databases")["status"] == "failed"
    assert "rds is angry" in run.step("databases")["detail"]
    notify.send_destroy_failure.assert_called_once()

    env.refresh_from_db()
    assert env.status == "ERROR"  # not left at DESTROYING — see _park_environment_error


def test_worker_failure_parks_environment_error_so_a_retry_is_not_blocked(make_nuke_run, monkeypatch):
    """Regression: before _park_environment_error, a step failure left Environment at
    DESTROYING (set by start_nuke), so start_nuke's own PROVISIONING/UPDATING/DESTROYING
    guard 409'd every retry, and the reaper's DESTROYING filter would silently re-drive
    the stuck row as a plain destroy — no leftovers/state_backend/deployment_role, and it
    deletes the Infrastructure row on success. ERROR sits outside both."""
    import api.services.nuke_worker as nw
    from api.services.nuke_worker import NukeWorker

    owner, infra, _env, _run = make_nuke_run(name="prod-infra")
    monkeypatch.setattr(nw._NukeContext, "step_apps", lambda self: (_ for _ in ()).throw(RuntimeError("boom")))

    with patch("api.services.nuke_worker.NotificationService"):
        NukeWorker.run(str(infra.id))

    resp = _start(APIRequestFactory(), owner, str(infra.id), "prod-infra")
    assert resp.status_code == 202


def test_worker_leftovers_after_verify_marks_run_failed(make_nuke_run, monkeypatch):
    import api.services.nuke_worker as nw
    from api.services.nuke_worker import NukeWorker

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    calls = []
    _patch_all_steps_success(monkeypatch, calls)

    def _verify_with_leftover(self):
        self.run.leftovers = [{"type": "ec2", "id": "sg-123", "reason": "still tagged"}]
        return {"leftovers_found": 1}
    monkeypatch.setattr(nw._NukeContext, "step_verify", _verify_with_leftover)

    with patch("api.services.nuke_worker.NotificationService"):
        NukeWorker.run(str(infra.id))

    run.refresh_from_db()
    assert run.status == "FAILED"
    assert run.leftovers == [{"type": "ec2", "id": "sg-123", "reason": "still tagged"}]
    # Real AWS: revoking access here made the retry fail with AssumeRole AccessDenied.
    # With leftovers, the role/trust entry is kept so a retry can still clean up.
    assert "deployment_role" not in calls
    assert run.step("deployment_role")["status"] == "skipped"


def test_worker_access_denied_reports_policy_refresh_required(make_nuke_run, monkeypatch):
    import api.services.nuke_worker as nw
    from api.services.nuke_worker import NukeWorker, PolicyRefreshRequiredForNuke

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    calls = []
    _patch_all_steps_success(monkeypatch, calls)

    def _denied(self):
        calls.append("leftovers")
        raise PolicyRefreshRequiredForNuke("AWS denied codebuild:DeleteProject")
    monkeypatch.setattr(nw._NukeContext, "step_leftovers", _denied)

    with patch("api.services.nuke_worker.NotificationService"):
        NukeWorker.run(str(infra.id))

    run.refresh_from_db()
    assert run.status == "FAILED"
    assert run.step("leftovers")["status"] == "policy_refresh_required"


def test_worker_runs_every_step_and_certifies_scopes_it_could_not_check(make_nuke_run, monkeypatch):
    """A denied read is not a leftover resource: state_backend, verify and deployment_role still run,
    the run completes, and the certificate names the unchecked scope instead of claiming nothing left."""
    import api.services.nuke_worker as nw
    from api.models.nuke_run import NukeRun
    from api.services.nuke_worker import NukeWorker

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    calls = []
    _patch_all_steps_success(monkeypatch, calls)
    unchecked = {"type": "unchecked", "kind": "unchecked", "id": "us-east-2: Elastic IPs", "status": "manual",
                 "owner": "sweep", "billable": False, "reason": "AWS denied ec2:DescribeAddresses ...",
                 "manual_commands": ["aws ec2 describe-addresses --region us-east-2"]}

    def _verify(self):
        calls.append("verify")
        self.run.leftovers = [unchecked]
        return {"checked": ["us-east-2", "untagged"], "leftovers_found": 1}
    monkeypatch.setattr(nw._NukeContext, "step_verify", _verify)

    with patch("api.services.nuke_worker.NotificationService") as notify:
        NukeWorker.run(str(infra.id))

    assert calls[-3:] == ["state_backend", "verify", "deployment_role"]
    run = NukeRun.objects.get(id=run.id)
    assert run.status == "COMPLETED"
    certificate = run.report["certificate"]
    assert certificate["unchecked_scopes"] == ["us-east-2: Elastic IPs"]
    assert certificate["checked_scopes"] == ["us-east-2", "untagged"]
    assert certificate["nothing_billable_left"] is False
    assert [m["id"] for m in certificate["manual"]] == ["us-east-2: Elastic IPs"]
    assert certificate["manual"][0]["manual_commands"] == ["aws ec2 describe-addresses --region us-east-2"]
    assert not any("failure" in str(c).lower() for c in notify.mock_calls)


def test_mock_infrastructure_run_never_touches_boto3(make_nuke_run, monkeypatch):
    from api.models.infrastructure import Infrastructure
    from api.services.nuke_worker import NukeWorker

    _owner, infra, _env, run = make_nuke_run(name="prod-infra", is_mock=True)
    with patch("api.cloud_providers.aws.teardown.nuke.boto3.client") as boto_client, \
         patch("api.cloud_providers.aws.teardown.nuke._nuke_applications", return_value={"deleted_count": 0, "errors": [], "log_groups": []}), \
         patch("api.services.terraform_worker.TerraformWorker.destroy") as destroy, \
         patch("api.services.nuke_worker.NotificationService"):

        def _fake_destroy(infra_id, nuke=False, retain_snapshots=False):
            from api.models.environment import Environment
            Environment.objects.filter(infrastructure_id=infra_id).update(status="DESTROYED", logs="[MOCK] destroyed")
        destroy.side_effect = _fake_destroy

        NukeWorker.run(str(infra.id))

    boto_client.assert_not_called()
    run.refresh_from_db()
    assert not Infrastructure.objects.filter(id=infra.id).exists()


# ── databases: pre-existing snapshot cleanup ─────────────────────────────────────

def test_databases_step_deletes_pre_existing_snapshots_per_engine(make_nuke_run):
    from api.models.database import Database
    from api.services.nuke_worker import _cleanup_database_snapshots, _NukeContext

    _owner, infra, env, run = make_nuke_run(name="prod-infra")
    pg = Database.objects.create(environment=env, name="pg", engine="postgres", engine_version="16",
                                  instance_class="db.t3.micro", allocated_storage=20, status="DELETED")
    doc = Database.objects.create(environment=env, name="doc", engine="docdb", engine_version="5.0",
                                   instance_class="db.t3.medium", allocated_storage=20, status="ACTIVE")
    Database.objects.create(environment=env, name="cache", engine="redis", engine_version="7",
                             instance_class="cache.t3.micro", status="DELETED")

    ctx = _NukeContext(infra=infra, run=run)
    fake_rds = MagicMock()
    with patch.object(_NukeContext, "boto_client", return_value=fake_rds):
        result = _cleanup_database_snapshots(ctx)

    fake_rds.delete_db_snapshot.assert_called_once_with(DBSnapshotIdentifier=pg.final_snapshot_id)
    fake_rds.delete_db_cluster_snapshot.assert_called_once_with(DBClusterSnapshotIdentifier=doc.final_snapshot_id)
    assert set(result["snapshots_deleted"]) == {pg.final_snapshot_id, doc.final_snapshot_id}


def test_databases_step_ignores_already_gone_snapshots(make_nuke_run):
    from api.models.database import Database
    from api.services.nuke_worker import _cleanup_database_snapshots, _NukeContext

    _owner, infra, env, run = make_nuke_run(name="prod-infra")
    Database.objects.create(environment=env, name="pg", engine="postgres", engine_version="16",
                             instance_class="db.t3.micro", allocated_storage=20, status="DELETED")

    ctx = _NukeContext(infra=infra, run=run)
    fake_rds = MagicMock()
    fake_rds.delete_db_snapshot.side_effect = ClientError(
        {"Error": {"Code": "DBSnapshotNotFound", "Message": "gone"}}, "DeleteDBSnapshot"
    )
    with patch.object(_NukeContext, "boto_client", return_value=fake_rds):
        result = _cleanup_database_snapshots(ctx)  # must not raise

    assert result["snapshots_deleted"] == []


def test_databases_step_access_denied_raises_policy_refresh(make_nuke_run):
    from api.models.database import Database
    from api.services.nuke_worker import (
        PolicyRefreshRequiredForNuke,
        _cleanup_database_snapshots,
        _NukeContext,
    )

    _owner, infra, env, run = make_nuke_run(name="prod-infra")
    Database.objects.create(environment=env, name="pg", engine="postgres", engine_version="16",
                             instance_class="db.t3.micro", allocated_storage=20, status="ACTIVE")

    ctx = _NukeContext(infra=infra, run=run)
    fake_rds = MagicMock()
    fake_rds.delete_db_snapshot.side_effect = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "nope"}}, "DeleteDBSnapshot"
    )
    with patch.object(_NukeContext, "boto_client", return_value=fake_rds), \
         pytest.raises(PolicyRefreshRequiredForNuke):
        _cleanup_database_snapshots(ctx)


# ── terraform teardown ──────────────────────────────────────────────────────────

def test_terraform_teardown_best_effort_deletes_app_sg_before_destroy(make_nuke_run):
    """Whether AWS's DeleteVpc tolerates a leftover non-default security group is
    unverified (see the PR notes) — deleting it before terraform runs removes the
    question for the case it matters."""
    from api.services.nuke_worker import _NukeContext, _run_terraform_teardown

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    ctx = _NukeContext(infra=infra, run=run)

    with patch("api.cloud_providers.aws.teardown.nuke._delete_app_security_group") as delete_sg, \
         patch("api.services.terraform_worker.TerraformWorker.destroy") as destroy:
        def _fake_destroy(infra_id, nuke=False, retain_snapshots=False):
            from api.models.environment import Environment
            Environment.objects.filter(infrastructure_id=infra_id).update(status="DESTROYED")
        destroy.side_effect = _fake_destroy

        _run_terraform_teardown(ctx)

    delete_sg.assert_called_once_with(ctx, str(infra.id))
    destroy.assert_called_once()


def test_terraform_teardown_survives_app_sg_delete_failure(make_nuke_run):
    """The pre-destroy SG delete is best-effort — a DependencyViolation or any other
    failure must not stop terraform from running; the leftovers step's own pass is the
    authoritative one."""
    from api.services.nuke_worker import _NukeContext, _run_terraform_teardown

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    ctx = _NukeContext(infra=infra, run=run)

    with patch("api.cloud_providers.aws.teardown.nuke._delete_app_security_group", side_effect=RuntimeError("DependencyViolation")), \
         patch("api.services.terraform_worker.TerraformWorker.destroy") as destroy:
        def _fake_destroy(infra_id, nuke=False, retain_snapshots=False):
            from api.models.environment import Environment
            Environment.objects.filter(infrastructure_id=infra_id).update(status="DESTROYED")
        destroy.side_effect = _fake_destroy

        _run_terraform_teardown(ctx)  # must not raise

    destroy.assert_called_once()


# ── deployment role + state backend: last-infra vs shared decision ─────────────

def test_deployment_role_keeps_role_and_edits_trust_when_other_infra_shares_the_account(make_nuke_run):
    from api.services.nuke_worker import _manage_deployment_role, _NukeContext

    owner, infra, _env, run = make_nuke_run(name="prod-infra")
    from api.models.infrastructure import Infrastructure
    Infrastructure.objects.create(
        user=owner, name="other-infra", cloud_provider="aws", max_cpu=1, max_memory=1,
        code=infra.code, metadata={"aws_region": "us-east-1"},
    )

    ctx = _NukeContext(infra=infra, run=run)
    fake_iam = MagicMock()
    fake_iam.get_role.return_value = {
        "Role": {"AssumeRolePolicyDocument": {
            "Statement": [{"Effect": "Allow", "Condition": {"StringEquals": {
                "sts:ExternalId": [str(infra.id), "other-external-id"],
            }}}],
        }},
    }
    with patch.object(_NukeContext, "boto_client", return_value=fake_iam), \
         patch.object(_NukeContext, "cfn_client") as fake_cfn_client:
        result = _manage_deployment_role(ctx)

    assert result["action"] == "kept"
    assert "shared with 1 other" in result["reason"]
    assert result["trust_updated"] is True
    fake_iam.update_assume_role_policy.assert_called_once()
    written_doc = fake_iam.update_assume_role_policy.call_args.kwargs["PolicyDocument"]
    assert str(infra.id) not in written_doc
    assert "other-external-id" in written_doc
    # A script-onboarded infra (onboarding_method defaults to "script") must never take
    # the CFN branch, even though both the shared-account and last-infra decisions are
    # otherwise identical.
    fake_cfn_client.assert_not_called()


def test_deployment_role_deletes_role_and_policy_when_last_infra(make_nuke_run):
    from api.services.nuke_worker import _manage_deployment_role, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    ctx = _NukeContext(infra=infra, run=run)

    fake_iam = MagicMock()
    fake_iam.list_attached_role_policies.return_value = {
        "AttachedPolicies": [{"PolicyName": "LaunchpadDeploymentPolicy", "PolicyArn": "arn:aws:iam::123456789012:policy/LaunchpadDeploymentPolicy"}],
    }
    fake_iam.list_role_policies.return_value = {"PolicyNames": []}
    fake_iam.list_policy_versions.return_value = {"Versions": [{"VersionId": "v1", "IsDefaultVersion": True}]}

    with patch.object(_NukeContext, "boto_client", return_value=fake_iam):
        result = _manage_deployment_role(ctx)

    fake_iam.detach_role_policy.assert_called_once()
    fake_iam.delete_role.assert_called_once_with(RoleName="LaunchpadDeploymentRole")
    assert result["action"] == "deleted"


def test_deployment_role_keeps_role_with_unexpected_attached_policy(make_nuke_run):
    from api.services.nuke_worker import _manage_deployment_role, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    ctx = _NukeContext(infra=infra, run=run)

    fake_iam = MagicMock()
    fake_iam.list_attached_role_policies.return_value = {
        "AttachedPolicies": [{"PolicyName": "SomeoneElsePolicy", "PolicyArn": "arn:aws:iam::123456789012:policy/SomeoneElsePolicy"}],
    }
    fake_iam.list_role_policies.return_value = {"PolicyNames": []}

    with patch.object(_NukeContext, "boto_client", return_value=fake_iam):
        result = _manage_deployment_role(ctx)

    fake_iam.delete_role.assert_not_called()
    assert result["action"] == "kept"
    assert "unexpected" in result["reason"]


def test_deployment_role_mock_mode_never_touches_boto3(make_nuke_run):
    from api.services.nuke_worker import _manage_deployment_role, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra", is_mock=True)
    ctx = _NukeContext(infra=infra, run=run)
    with patch("api.cloud_providers.aws.teardown.nuke.boto3.client") as boto_client:
        result = _manage_deployment_role(ctx)

    boto_client.assert_not_called()
    assert result == {"mock": True}


# ── deployment role: CFN-onboarded branch ───────────────────────────────────────

def _cfn_describe_stacks_response(external_ids: list) -> dict:
    return {
        "Stacks": [{
            "StackStatus": "UPDATE_COMPLETE",
            "Parameters": [
                {"ParameterKey": "ExternalIds", "ParameterValue": ",".join(external_ids)},
                {"ParameterKey": "LaunchpadPlatformAccountId", "ParameterValue": "111111111111"},
                {"ParameterKey": "LaunchpadPlatformUser", "ParameterValue": "launchpad"},
            ],
        }],
    }


def test_deployment_role_cfn_shared_account_shrinks_external_ids(make_nuke_run):
    """Non-last CFN infra: UpdateStack against infra.cfn_stack_name, ExternalIds read
    from DescribeStacks (never the DB) minus this infra's id, every other parameter
    carried forward with UsePreviousValue, polled to UPDATE_COMPLETE."""
    from api.services.nuke_worker import _manage_deployment_role, _NukeContext

    owner, infra, _env, run = make_nuke_run(name="prod-infra")
    infra.onboarding_method = "cloudformation"
    infra.cfn_stack_name = "LaunchpadDeploymentRole"
    infra.save()
    from api.models.infrastructure import Infrastructure
    Infrastructure.objects.create(
        user=owner, name="other-infra", cloud_provider="aws", max_cpu=1, max_memory=1,
        code=infra.code, metadata={"aws_region": "us-east-1"},
    )

    ctx = _NukeContext(infra=infra, run=run)
    fake_cfn = MagicMock()
    fake_cfn.describe_stacks.return_value = _cfn_describe_stacks_response(
        [str(infra.id), "other-external-id"]
    )
    with patch.object(_NukeContext, "cfn_client", return_value=fake_cfn), \
         patch("api.cloud_providers.aws.teardown.nuke.time.sleep"):
        result = _manage_deployment_role(ctx)

    assert result["action"] == "kept"
    assert "shared with 1 other" in result["reason"]
    assert result["stack_updated"] is True
    fake_cfn.update_stack.assert_called_once_with(
        StackName="LaunchpadDeploymentRole",
        UsePreviousTemplate=True,
        Parameters=[
            {"ParameterKey": "ExternalIds", "ParameterValue": "other-external-id"},
            {"ParameterKey": "LaunchpadPlatformAccountId", "UsePreviousValue": True},
            {"ParameterKey": "LaunchpadPlatformUser", "UsePreviousValue": True},
        ],
        Capabilities=["CAPABILITY_NAMED_IAM"],
    )


def test_deployment_role_cfn_update_stack_no_updates_is_success(make_nuke_run):
    """AWS's 'No updates are to be performed' ValidationError means the stack already
    reflects the narrowed ExternalIds — a success, not a failure."""
    from api.services.nuke_worker import _manage_deployment_role, _NukeContext

    owner, infra, _env, run = make_nuke_run(name="prod-infra")
    infra.onboarding_method = "cloudformation"
    infra.cfn_stack_name = "LaunchpadDeploymentRole"
    infra.save()
    from api.models.infrastructure import Infrastructure
    Infrastructure.objects.create(
        user=owner, name="other-infra", cloud_provider="aws", max_cpu=1, max_memory=1,
        code=infra.code, metadata={"aws_region": "us-east-1"},
    )

    ctx = _NukeContext(infra=infra, run=run)
    fake_cfn = MagicMock()
    fake_cfn.describe_stacks.return_value = _cfn_describe_stacks_response(
        [str(infra.id), "other-external-id"]
    )
    fake_cfn.update_stack.side_effect = ClientError(
        {"Error": {"Code": "ValidationError", "Message": "No updates are to be performed on stack"}},
        "UpdateStack",
    )
    with patch.object(_NukeContext, "cfn_client", return_value=fake_cfn):
        result = _manage_deployment_role(ctx)

    assert result["stack_updated"] is False
    assert result["reason"] == "no updates to be performed"


def test_deployment_role_cfn_update_stack_rollback_is_step_failure(make_nuke_run):
    """A terminal UPDATE_ROLLBACK_COMPLETE means the update itself was rejected — a
    step failure, not a transient error to silently retry."""
    from api.services.nuke_worker import _manage_deployment_role, _NukeContext

    owner, infra, _env, run = make_nuke_run(name="prod-infra")
    infra.onboarding_method = "cloudformation"
    infra.cfn_stack_name = "LaunchpadDeploymentRole"
    infra.save()
    from api.models.infrastructure import Infrastructure
    Infrastructure.objects.create(
        user=owner, name="other-infra", cloud_provider="aws", max_cpu=1, max_memory=1,
        code=infra.code, metadata={"aws_region": "us-east-1"},
    )

    ctx = _NukeContext(infra=infra, run=run)
    fake_cfn = MagicMock()
    rolled_back = _cfn_describe_stacks_response([str(infra.id), "other-external-id"])
    rolled_back["Stacks"][0]["StackStatus"] = "UPDATE_ROLLBACK_COMPLETE"
    fake_cfn.describe_stacks.side_effect = [
        _cfn_describe_stacks_response([str(infra.id), "other-external-id"]),  # parameter read
        rolled_back,  # poll
    ]
    with patch.object(_NukeContext, "cfn_client", return_value=fake_cfn), \
         patch("api.cloud_providers.aws.teardown.nuke.time.sleep"), \
         pytest.raises(RuntimeError, match="UPDATE_ROLLBACK_COMPLETE"):
        _manage_deployment_role(ctx)


def test_deployment_role_cfn_update_stack_polls_through_in_progress(make_nuke_run):
    """A non-terminal poll result keeps polling (sleeping in between) until a terminal
    status is reached."""
    from api.services.nuke_worker import _manage_deployment_role, _NukeContext

    owner, infra, _env, run = make_nuke_run(name="prod-infra")
    infra.onboarding_method = "cloudformation"
    infra.cfn_stack_name = "LaunchpadDeploymentRole"
    infra.save()
    from api.models.infrastructure import Infrastructure
    Infrastructure.objects.create(
        user=owner, name="other-infra", cloud_provider="aws", max_cpu=1, max_memory=1,
        code=infra.code, metadata={"aws_region": "us-east-1"},
    )

    ctx = _NukeContext(infra=infra, run=run)
    fake_cfn = MagicMock()
    in_progress = _cfn_describe_stacks_response([str(infra.id), "other-external-id"])
    in_progress["Stacks"][0]["StackStatus"] = "UPDATE_IN_PROGRESS"
    complete = _cfn_describe_stacks_response([str(infra.id), "other-external-id"])
    fake_cfn.describe_stacks.side_effect = [
        _cfn_describe_stacks_response([str(infra.id), "other-external-id"]),  # parameter read
        in_progress,  # first poll
        complete,  # second poll
    ]
    with patch.object(_NukeContext, "cfn_client", return_value=fake_cfn), \
         patch("api.cloud_providers.aws.teardown.nuke.time.sleep") as sleep:
        result = _manage_deployment_role(ctx)

    assert result["stack_updated"] is True
    sleep.assert_called_once()


def test_deployment_role_cfn_shared_account_refuses_empty_external_ids(make_nuke_run):
    """others (DB) is non-empty but the stack's own ExternalIds parameter has no one
    besides this infra — never attempt UpdateStack with an empty list."""
    from api.services.nuke_worker import _manage_deployment_role, _NukeContext

    owner, infra, _env, run = make_nuke_run(name="prod-infra")
    infra.onboarding_method = "cloudformation"
    infra.cfn_stack_name = "LaunchpadDeploymentRole"
    infra.save()
    from api.models.infrastructure import Infrastructure
    Infrastructure.objects.create(
        user=owner, name="other-infra", cloud_provider="aws", max_cpu=1, max_memory=1,
        code=infra.code, metadata={"aws_region": "us-east-1"},
    )

    ctx = _NukeContext(infra=infra, run=run)
    fake_cfn = MagicMock()
    fake_cfn.describe_stacks.return_value = _cfn_describe_stacks_response([str(infra.id)])
    with patch.object(_NukeContext, "cfn_client", return_value=fake_cfn), \
         pytest.raises(RuntimeError, match="empty"):
        _manage_deployment_role(ctx)
    fake_cfn.update_stack.assert_not_called()


def test_deployment_role_cfn_last_infra_returns_customer_delete_required(make_nuke_run):
    from api.services.nuke_worker import _manage_deployment_role, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    infra.onboarding_method = "cloudformation"
    infra.cfn_stack_name = "my-renamed-stack"
    infra.save()

    ctx = _NukeContext(infra=infra, run=run)
    with patch.object(_NukeContext, "cfn_client") as fake_cfn_client, \
         patch.object(_NukeContext, "boto_client", return_value=_no_role()) as fake_boto_client:
        result = _manage_deployment_role(ctx)

    assert result["action"] == "customer_delete_required"
    assert "my-renamed-stack" in result["console_url"]
    # The platform never calls DeleteStack (or anything else) on its own last stack; it only reads the role.
    fake_cfn_client.assert_not_called()
    assert not [c for c in fake_boto_client.return_value.method_calls if c[0].startswith(("delete", "update", "detach"))]


def test_cfn_console_url_encodes_a_tag_supplied_stack_name(make_nuke_run):
    """cfn_stack_name comes from a role tag the customer controls; it must not be able to
    break out of the stackId query value."""
    from api.services.nuke_worker import _cfn_console_url

    _owner, infra, _env, _run = make_nuke_run(name="prod-infra")
    infra.cfn_stack_name = 'x"&region=evil#<script>'
    url = _cfn_console_url(infra)
    assert url.endswith("stackId=x%22%26region%3Devil%23%3Cscript%3E")


def test_deployment_role_cfn_last_infra_falls_back_to_iam_console_without_stack_name(make_nuke_run):
    from api.services.nuke_worker import _manage_deployment_role, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    infra.onboarding_method = "cloudformation"
    infra.cfn_stack_name = None
    infra.save()

    ctx = _NukeContext(infra=infra, run=run)
    with patch.object(_NukeContext, "boto_client", return_value=_no_role()):
        result = _manage_deployment_role(ctx)

    assert result["action"] == "customer_delete_required"
    assert "iamv2/home#/roles/details/LaunchpadDeploymentRole" in result["console_url"]
    assert "cloudformation" not in result["console_url"]


def test_nuke_run_cfn_last_infra_notifies_success_with_manual_step_url(make_nuke_run, monkeypatch):
    """End-to-end: the last-infra CFN detail's console_url is surfaced on the
    destroy-success notification the same way `_notify_failure` surfaces a step's
    error — read from the step's own persisted detail."""
    import api.services.nuke_worker as nw
    from api.models.infrastructure import Infrastructure
    from api.services.nuke_worker import NukeWorker

    _owner, infra, _env, _run = make_nuke_run(name="prod-infra")
    infra.onboarding_method = "cloudformation"
    infra.cfn_stack_name = "LaunchpadDeploymentRole"
    infra.save()

    calls = []
    _patch_all_steps_success(monkeypatch, calls)
    monkeypatch.setattr(
        nw._NukeContext, "step_deployment_role",
        lambda self: nw._cfn_last_infra_detail(self.infra),
    )

    with patch("api.services.nuke_worker.NotificationService") as notification, \
         patch("api.services.platform_dns.teardown.has_live_dns_state", return_value=False):
        NukeWorker.run(str(infra.id))

    assert not Infrastructure.objects.filter(id=infra.id).exists()
    notification.send_destroy_success.assert_called_once()
    _args, kwargs = notification.send_destroy_success.call_args
    assert kwargs["manual_step_url"] is not None
    assert "LaunchpadDeploymentRole" in kwargs["manual_step_url"]


def test_state_backend_kept_when_other_infra_shares_the_account_and_region(make_nuke_run):
    from api.services.nuke_worker import _manage_state_backend, _NukeContext

    owner, infra, _env, run = make_nuke_run(name="prod-infra")
    from api.models.infrastructure import Infrastructure
    Infrastructure.objects.create(
        user=owner, name="other-infra", cloud_provider="aws", max_cpu=1, max_memory=1,
        code=infra.code, metadata={"aws_region": "us-east-1"},
    )

    ctx = _NukeContext(infra=infra, run=run)
    clients = _empty_state_clients()
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: _edge_or(clients, service, region)):
        result = _manage_state_backend(ctx)

    # The shared bucket itself is never deleted or emptied — only this infra's own prefix.
    clients["s3"].delete_bucket.assert_not_called()
    clients["dynamodb"].delete_table.assert_not_called()
    (_, kwargs), = [c for c in clients["s3"].get_paginator.return_value.paginate.call_args_list]
    assert kwargs["Prefix"] == f"infra/{infra.id}/"
    assert result["action"] == "kept"
    assert "shared with 1 other" in result["reason"]


def test_state_backend_kept_when_other_infra_in_account_claims_a_different_region(make_nuke_run):
    """A missing/stale metadata.aws_region on another infra must never let nuke empty a
    state bucket that infra may still use: any other infra in the account keeps it."""
    from api.services.nuke_worker import _manage_state_backend, _NukeContext

    owner, infra, _env, run = make_nuke_run(name="prod-infra")
    from api.models.infrastructure import Infrastructure
    Infrastructure.objects.create(
        user=owner, name="other-region-infra", cloud_provider="aws", max_cpu=1, max_memory=1,
        code=infra.code, metadata={"aws_region": "eu-west-1"},
    )
    Infrastructure.objects.create(
        user=owner, name="no-region-infra", cloud_provider="aws", max_cpu=1, max_memory=1,
        code=infra.code, metadata={},
    )

    ctx = _NukeContext(infra=infra, run=run)
    clients = _empty_state_clients()
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: _edge_or(clients, service, region)):
        result = _manage_state_backend(ctx)

    # The shared bucket itself is never deleted or emptied — only this infra's own prefix.
    clients["s3"].delete_bucket.assert_not_called()
    clients["dynamodb"].delete_table.assert_not_called()
    (_, kwargs), = [c for c in clients["s3"].get_paginator.return_value.paginate.call_args_list]
    assert kwargs["Prefix"] == f"infra/{infra.id}/"
    assert result["action"] == "kept"
    assert "shared with 2 other" in result["reason"]


def test_state_backend_deleted_when_last_infra_in_account_and_region(make_nuke_run):
    from api.services.nuke_worker import _manage_state_backend, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    ctx = _NukeContext(infra=infra, run=run)

    fake_s3 = MagicMock()
    fake_s3.get_paginator.return_value.paginate.return_value = [{"Versions": [], "DeleteMarkers": []}]
    fake_s3.list_objects_v2.return_value = {"CommonPrefixes": [{"Prefix": f"infra/{infra.id}/"}]}
    fake_dynamodb = MagicMock()
    fake_dynamodb.get_paginator.return_value.paginate.return_value = [{"Items": []}]
    clients = {"s3": fake_s3, "dynamodb": fake_dynamodb, "iam": _no_role()}

    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: _edge_or(clients, service, region)):
        result = _manage_state_backend(ctx)

    fake_s3.delete_bucket.assert_called_once()
    fake_dynamodb.delete_table.assert_called_once()
    assert result["bucket_deleted"] is True
    assert result["table_deleted"] is True


# ── verify ───────────────────────────────────────────────────────────────────────

def _no_role():
    iam = MagicMock()
    iam.get_role.side_effect = ClientError({"Error": {"Code": "NoSuchEntity", "Message": "x"}}, "GetRole")
    return iam


def _empty_state_clients():
    s3 = MagicMock()
    s3.list_objects_v2.return_value = {"CommonPrefixes": []}
    s3.list_object_versions.return_value = {}
    s3.get_paginator.return_value.paginate.return_value = [{"Versions": [], "DeleteMarkers": []}]
    dynamodb = MagicMock()
    dynamodb.get_item.return_value = {}
    dynamodb.get_paginator.return_value.paginate.return_value = [{"Items": []}]
    return {"s3": s3, "dynamodb": dynamodb, "iam": _no_role()}


def _no_log_groups():
    logs = MagicMock()
    logs.describe_log_groups.return_value = {"logGroups": []}
    return logs


def _edge_or(clients, service, region):
    """The verifier also scans us-east-1 (CloudFront, edge certificates); these tests' leftovers are regional."""
    if region is not None and service == "resourcegroupstaggingapi":
        empty = MagicMock()
        empty.get_paginator.return_value.paginate.return_value = [{"ResourceTagMappingList": []}]
        return empty
    return clients[service]


def test_verify_reports_tagged_leftovers(make_nuke_run):
    from api.services.nuke_worker import _NukeContext, _verify_nothing_left

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    ctx = _NukeContext(infra=infra, run=run)

    fake_tagging = MagicMock()
    fake_tagging.get_paginator.return_value.paginate.return_value = [
        {"ResourceTagMappingList": [{"ResourceARN": "arn:aws:ec2:us-east-1:123456789012:security-group/sg-abc"}]},
    ]
    fake_codebuild = MagicMock()
    fake_codebuild.batch_get_projects.return_value = {"projects": []}
    fake_iam = MagicMock()
    fake_iam.get_role.side_effect = ClientError({"Error": {"Code": "NoSuchEntity", "Message": "x"}}, "GetRole")
    fake_ec2 = MagicMock()
    fake_ec2.describe_security_groups.return_value = {"SecurityGroups": [{"GroupId": "sg-abc"}]}
    clients = {"resourcegroupstaggingapi": fake_tagging, "codebuild": fake_codebuild, "iam": fake_iam, "rds": MagicMock(), "logs": _no_log_groups(), "ec2": fake_ec2, **_empty_state_clients()}

    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: _edge_or(clients, service, region)):
        result = _verify_nothing_left(ctx)

    assert result["leftovers_found"] == 1
    assert ctx.run.leftovers[0]["id"] == "arn:aws:ec2:us-east-1:123456789012:security-group/sg-abc"


def test_verify_clean_reports_no_leftovers(make_nuke_run):
    from api.services.nuke_worker import _NukeContext, _verify_nothing_left

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    ctx = _NukeContext(infra=infra, run=run)

    fake_tagging = MagicMock()
    fake_tagging.get_paginator.return_value.paginate.return_value = [{"ResourceTagMappingList": []}]
    fake_codebuild = MagicMock()
    fake_codebuild.batch_get_projects.return_value = {"projects": []}
    fake_iam = MagicMock()
    fake_iam.get_role.side_effect = ClientError({"Error": {"Code": "NoSuchEntity", "Message": "x"}}, "GetRole")
    clients = {"resourcegroupstaggingapi": fake_tagging, "codebuild": fake_codebuild, "iam": fake_iam, "rds": MagicMock(), "logs": _no_log_groups(), "ec2": MagicMock(), **_empty_state_clients()}

    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: _edge_or(clients, service, region)):
        result = _verify_nothing_left(ctx)

    assert result["leftovers_found"] == 0
    assert ctx.run.leftovers == []


def test_mock_verify_reports_clean_with_no_aws_calls(make_nuke_run):
    from api.services.nuke_worker import _NukeContext, _verify_nothing_left

    _owner, infra, _env, run = make_nuke_run(name="prod-infra", is_mock=True)
    ctx = _NukeContext(infra=infra, run=run)

    with patch("api.cloud_providers.aws.teardown.nuke.boto3.client") as boto_client:
        result = _verify_nothing_left(ctx)

    boto_client.assert_not_called()
    assert result == {"mock": True}
    assert ctx.run.leftovers == []


def test_apps_step_fails_when_application_service_refuses():
    """Real AWS: a 403 from application-service parsed as a dict without "errors" and
    the apps step reported success with nothing deleted."""
    from api.cloud_providers.aws.teardown import nuke as nuke_worker

    response = MagicMock(status_code=403, text='{"detail":"Authentication credentials were not provided."}')
    response.json.return_value = {"detail": "Authentication credentials were not provided."}
    with patch("api.cloud_providers.aws.teardown.nuke.ResilientHttpClient") as client_cls:
        client_cls.return_value.post.return_value = response
        with pytest.raises(RuntimeError, match="HTTP 403"):
            nuke_worker._nuke_applications("01a0eaf1-1c80-7fc2-b2d2-eda435072025")


def test_verify_ignores_a_nat_gateway_already_in_deleted_state(make_nuke_run):
    """Real AWS: terraform destroy had deleted the NAT gateway, but the tagging API still
    listed it (NAT gateways stay describable as "deleted" for ~1h) and verify failed the run."""
    from api.services.nuke_worker import _NukeContext, _tagged_leftovers

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    ctx = _NukeContext(infra=infra, run=run)
    gone = "arn:aws:ec2:us-east-1:123456789012:natgateway/nat-gone"
    live = "arn:aws:ec2:us-east-1:123456789012:natgateway/nat-live"
    tagging = MagicMock()
    tagging.get_paginator.return_value.paginate.return_value = [
        {"ResourceTagMappingList": [{"ResourceARN": gone}, {"ResourceARN": live}]}
    ]
    ec2 = MagicMock()
    ec2.describe_nat_gateways.side_effect = lambda NatGatewayIds: {
        "NatGateways": [{"State": "deleted" if NatGatewayIds == ["nat-gone"] else "available"}]
    }
    clients = {"resourcegroupstaggingapi": tagging, "ec2": ec2}
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: _edge_or(clients, service, region)):
        leftovers = _tagged_leftovers(ctx, str(infra.id))

    assert [item["id"] for item in leftovers] == [live]


@pytest.mark.parametrize("module,view", [
    ("api.views.custom_domain_internal", "custom_domain_disable_for_application"),
    ("api.views.infrastructure_internal", "infrastructure_exit_status"),
])
def test_internal_views_need_no_user_only_the_internal_token(module, view):
    """Machine-to-machine views: no user JWT is ever sent, so the production default
    IsAuthenticated would 403 every call. The internal token is the trust boundary."""
    import importlib

    from rest_framework.permissions import AllowAny

    cls = getattr(importlib.import_module(module), view).cls
    assert list(cls.authentication_classes) == []
    assert list(cls.permission_classes) == [AllowAny]


def test_cluster_log_groups_are_deleted_and_verified(make_nuke_run):
    """Real AWS: /aws/eks/<cluster>/cluster (created by EKS, outside Terraform) survived a
    nuke that otherwise verified clean. Same class: ECS Container Insights."""
    from api.services.nuke_worker import (
        _delete_cluster_log_groups,
        _NukeContext,
        _untagged_leftovers,
    )

    _owner, infra, env, run = make_nuke_run(name="prod-infra")
    env.cluster_arn = "arn:aws:eks:us-east-1:123456789012:cluster/infra-abc-123"
    env.save(update_fields=["cluster_arn"])
    ctx = _NukeContext(infra=infra, run=run)
    eks_group = "/aws/eks/infra-abc-123/cluster"

    logs = MagicMock()
    assert _delete_cluster_log_groups_with(ctx, logs, _delete_cluster_log_groups) == [
        eks_group, "/aws/ecs/containerinsights/infra-abc-123/performance",
        "/aws/containerinsights/infra-abc-123/application",
        "/aws/containerinsights/infra-abc-123/dataplane",
        "/aws/containerinsights/infra-abc-123/host",
        "/aws/containerinsights/infra-abc-123/performance",
    ]

    logs.describe_log_groups.side_effect = lambda logGroupNamePrefix: {
        "logGroups": [{"logGroupName": eks_group}] if logGroupNamePrefix == eks_group else []
    }
    codebuild = MagicMock()
    codebuild.batch_get_projects.return_value = {"projects": []}
    clients = {"logs": logs, "codebuild": codebuild, "iam": MagicMock(), "rds": MagicMock(), "ec2": MagicMock(), **_empty_state_clients()}
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: _edge_or(clients, service, region)), \
         patch("api.cloud_providers.aws.teardown.nuke._iam_role_exists", return_value=False):
        leftovers = _untagged_leftovers(ctx, str(infra.id))

    assert {"type": "log_group", "id": eks_group, "reason": "still present"} in leftovers


def _delete_cluster_log_groups_with(ctx, logs, fn):
    with patch.object(type(ctx), "boto_client", lambda self, service: logs):
        return fn(ctx)


def test_kept_backend_still_deletes_this_infras_own_state_and_lock_rows(make_nuke_run):
    """Real AWS after nuking e2e-eks: the shared bucket was rightly kept, but 12 versions
    of infra/<id>/terraform.tfstate and its -md5 lock row were left behind."""
    from api.models.infrastructure import Infrastructure
    from api.services.nuke_worker import _manage_state_backend, _NukeContext

    owner, infra, _env, run = make_nuke_run(name="prod-infra")
    Infrastructure.objects.create(user=owner, name="other", cloud_provider="aws", max_cpu=1,
                                  max_memory=1, code=infra.code, metadata={})
    ctx = _NukeContext(infra=infra, run=run)
    clients = _empty_state_clients()
    clients["s3"].get_paginator.return_value.paginate.return_value = [{
        "Versions": [{"Key": f"infra/{infra.id}/terraform.tfstate", "VersionId": str(v)} for v in range(12)],
        "DeleteMarkers": [],
    }]
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: _edge_or(clients, service, region)):
        result = _manage_state_backend(ctx)

    assert result["action"] == "kept"
    assert result["own_state"]["state_versions_deleted"] == 12
    deleted_ids = [c.kwargs["Key"]["LockID"]["S"] for c in clients["dynamodb"].delete_item.call_args_list]
    assert all(f"infra/{infra.id}/terraform.tfstate" in lock_id for lock_id in deleted_ids)
    assert any(lock_id.endswith("-md5") for lock_id in deleted_ids)


def test_verify_flags_this_infras_state_if_still_present(make_nuke_run):
    from api.services.nuke_worker import _NukeContext, _own_state_leftovers

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    ctx = _NukeContext(infra=infra, run=run)
    clients = _empty_state_clients()
    clients["s3"].list_object_versions.return_value = {"Versions": [{"Key": "k", "VersionId": "1"}]}
    clients["dynamodb"].get_item.side_effect = lambda TableName, Key: (
        {"Item": Key} if Key["LockID"]["S"].endswith("-md5") else {}
    )
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: _edge_or(clients, service, region)):
        leftovers = _own_state_leftovers(ctx)

    assert {item["type"] for item in leftovers} == {"terraform_state", "terraform_lock"}


def test_leftovers_sweeps_every_tagged_task_definition_revision(make_nuke_run):
    """Real AWS (e2e-ecs): revisions 1-12 were still ACTIVE after the nuke."""
    from api.services.nuke_worker import _delete_tagged_task_definitions, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    ctx = _NukeContext(infra=infra, run=run)
    arns = [f"arn:aws:ecs:us-east-1:123456789012:task-definition/web:{n}" for n in range(1, 13)]
    tagging = MagicMock()
    tagging.get_paginator.return_value.paginate.return_value = [
        {"ResourceTagMappingList": [{"ResourceARN": a} for a in arns]}
    ]
    ecs = MagicMock()
    clients = {"resourcegroupstaggingapi": tagging, "ecs": ecs}
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: _edge_or(clients, service, region)):
        deleted = _delete_tagged_task_definitions(ctx)

    assert deleted == arns
    assert ecs.deregister_task_definition.call_count == 12
    batches = [c.kwargs["taskDefinitions"] for c in ecs.delete_task_definitions.call_args_list]
    assert [len(b) for b in batches] == [10, 2]


def test_verify_ignores_deleted_vpc_resources_the_tagging_api_still_lists(make_nuke_run):
    """Real AWS: verify failed a nuke on a subnet terraform had already destroyed; the
    tagging API kept listing it while describe-subnets returned InvalidSubnetID.NotFound."""
    from api.services.nuke_worker import _is_deleted_tombstone, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    ctx = _NukeContext(infra=infra, run=run)
    ec2 = MagicMock()
    ec2.describe_subnets.side_effect = ClientError(
        {"Error": {"Code": "InvalidSubnetID.NotFound", "Message": "gone"}}, "DescribeSubnets",
    )
    ec2.describe_vpcs.return_value = {"Vpcs": [{"VpcId": "vpc-live"}]}
    ec2.describe_security_groups.return_value = {"SecurityGroups": []}
    with patch.object(_NukeContext, "boto_client", lambda self, service: ec2):
        assert _is_deleted_tombstone(ctx, "arn:aws:ec2:us-east-1:123456789012:subnet/subnet-gone")
        assert _is_deleted_tombstone(ctx, "arn:aws:ec2:us-east-1:123456789012:security-group/sg-gone")
        assert not _is_deleted_tombstone(ctx, "arn:aws:ec2:us-east-1:123456789012:vpc/vpc-live")
    ec2.describe_subnets.assert_called_once_with(SubnetIds=["subnet-gone"])


def test_verify_ignores_inactive_ecs_services_and_stopped_tasks(make_nuke_run):
    """Real AWS: after a clean teardown the tagging API still listed the app's ECS service
    (INACTIVE) and its last task (STOPPED); verify failed the nuke on them."""
    from api.services.nuke_worker import _is_deleted_tombstone, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    ctx = _NukeContext(infra=infra, run=run)
    ecs = MagicMock()
    ecs.describe_services.side_effect = lambda cluster, services: {
        "services": [{"status": "INACTIVE" if services[0].endswith("/gone") else "ACTIVE"}]
    }
    ecs.describe_tasks.side_effect = lambda cluster, tasks: {
        "tasks": [{"lastStatus": "STOPPED" if tasks[0].endswith("/t-old") else "RUNNING"}]
    }
    base = "arn:aws:ecs:us-east-1:123456789012"
    with patch.object(_NukeContext, "boto_client", lambda self, service: ecs):
        assert _is_deleted_tombstone(ctx, f"{base}:service/c/gone")
        assert not _is_deleted_tombstone(ctx, f"{base}:service/c/live")
        assert _is_deleted_tombstone(ctx, f"{base}:task/c/t-old")
        assert not _is_deleted_tombstone(ctx, f"{base}:task/c/t-live")
    ecs.describe_services.assert_any_call(cluster="c", services=[f"{base}:service/c/gone"])


def test_verify_ignores_ecs_services_and_tasks_whose_cluster_is_gone(make_nuke_run):
    """Terraform deleted the cluster, but the tagging API still listed its service; describing
    it raises ClusterNotFoundException, and verify failed the nuke. Found by the Floci run."""
    from api.services.nuke_worker import _is_deleted_tombstone, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    ctx = _NukeContext(infra=infra, run=run)
    ecs = MagicMock()
    ecs.describe_services.side_effect = ClientError(
        {"Error": {"Code": "ClusterNotFoundException", "Message": "Cluster not found."}}, "DescribeServices",
    )
    ecs.describe_tasks.side_effect = ClientError(
        {"Error": {"Code": "ClusterNotFoundException", "Message": "Cluster not found."}}, "DescribeTasks",
    )
    base = "arn:aws:ecs:us-east-1:123456789012"
    with patch.object(_NukeContext, "boto_client", lambda self, service: ecs):
        assert _is_deleted_tombstone(ctx, f"{base}:service/c/web")
        assert _is_deleted_tombstone(ctx, f"{base}:task/c/t-1")


def test_verify_still_reports_ecs_service_on_other_errors(make_nuke_run):
    from api.services.nuke_worker import _is_deleted_tombstone, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    ctx = _NukeContext(infra=infra, run=run)
    ecs = MagicMock()
    ecs.describe_services.side_effect = ClientError(
        {"Error": {"Code": "ServerException", "Message": "boom"}}, "DescribeServices",
    )
    with patch.object(_NukeContext, "boto_client", lambda self, service: ecs):
        assert not _is_deleted_tombstone(ctx, "arn:aws:ecs:us-east-1:123456789012:service/c/web")


def test_verify_ignores_inactive_ecs_cluster_and_deleting_task_definitions(make_nuke_run):
    from api.services.nuke_worker import _is_deleted_tombstone, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    ctx = _NukeContext(infra=infra, run=run)
    ecs = MagicMock()
    ecs.describe_clusters.return_value = {"clusters": [{"status": "INACTIVE"}]}
    ecs.describe_task_definition.side_effect = lambda taskDefinition: {
        "taskDefinition": {"status": "DELETE_IN_PROGRESS" if taskDefinition.endswith(":1") else "ACTIVE"}
    }
    with patch.object(_NukeContext, "boto_client", lambda self, service: ecs):
        assert _is_deleted_tombstone(ctx, "arn:aws:ecs:us-east-1:123456789012:cluster/c")
        assert _is_deleted_tombstone(ctx, "arn:aws:ecs:us-east-1:123456789012:task-definition/web:1")
        assert not _is_deleted_tombstone(ctx, "arn:aws:ecs:us-east-1:123456789012:task-definition/web:2")



def test_verify_scans_the_edge_region_for_cloudfront_leftovers(make_nuke_run):
    from api.services.nuke_worker import _NukeContext, _verify_nothing_left

    _owner, infra, _env, run = make_nuke_run(name="edge-infra")
    infra.metadata = {**(infra.metadata or {}), "aws_region": "eu-west-1"}
    infra.save(update_fields=["metadata"])
    ctx = _NukeContext(infra=infra, run=run)
    regional = MagicMock()
    regional.get_paginator.return_value.paginate.return_value = [{"ResourceTagMappingList": []}]
    edge = MagicMock()
    edge.get_paginator.return_value.paginate.return_value = [
        {"ResourceTagMappingList": [{"ResourceARN": "arn:aws:cloudfront::123456789012:distribution/E1ABC"}]},
    ]
    fake_codebuild = MagicMock()
    fake_codebuild.batch_get_projects.return_value = {"projects": []}
    fake_iam = MagicMock()
    fake_iam.get_role.side_effect = ClientError({"Error": {"Code": "NoSuchEntity", "Message": "x"}}, "GetRole")
    clients = {"codebuild": fake_codebuild, "iam": fake_iam, "rds": MagicMock(), "logs": _no_log_groups(),
               "ec2": MagicMock(), **_empty_state_clients()}

    def client(self, service, region=None):
        if service == "resourcegroupstaggingapi":
            return edge if region == "us-east-1" else regional
        return clients[service]

    with patch.object(_NukeContext, "boto_client", client):
        _verify_nothing_left(ctx)
    assert [l["id"] for l in ctx.run.leftovers] == ["arn:aws:cloudfront::123456789012:distribution/E1ABC"]


def _domain(infra, hostname, status):
    from api.models.custom_domain import CustomDomain

    return CustomDomain.objects.create(
        infrastructure=infra, hostname=hostname, status=status, routing_mode="cdn",
        expires_at=timezone.now() + timedelta(days=1),
    )


def test_custom_domains_step_repeats_teardown_until_every_domain_is_disabled(make_nuke_run, monkeypatch):
    from api.cloud_providers.aws.teardown import nuke as nuke_worker
    from api.models.custom_domain import CustomDomain
    from api.services.custom_domain_service import CustomDomainService
    from api.services.nuke_worker import _NukeContext, _teardown_custom_domains

    _owner, infra, _env, run = make_nuke_run(name="cd-infra")
    _domain(infra, "a.example.com", "VALIDATED")
    _domain(infra, "b.example.com", "DISABLED")
    calls = []

    def teardown(self, infra_arg):
        calls.append(1)
        if len(calls) == 2:
            CustomDomain.objects.filter(infrastructure=infra_arg).update(status="DISABLED")

    monkeypatch.setattr(nuke_worker.time, "sleep", lambda *_: None)
    ctx = _NukeContext(infra=infra, run=run)
    ctx.mock = False
    with patch.object(CustomDomainService, "teardown_for_infrastructure", teardown):
        result = _teardown_custom_domains(ctx)
    assert result == {"removed": 1} and len(calls) == 2


def test_custom_domains_step_fails_before_the_role_is_touched(make_nuke_run, monkeypatch):
    from api.cloud_providers.aws.teardown import nuke as nuke_worker
    from api.services.custom_domain_service import CustomDomainService
    from api.services.nuke_worker import _NukeContext, _teardown_custom_domains

    _owner, infra, _env, run = make_nuke_run(name="cd-stuck")
    _domain(infra, "stuck.example.com", "DISABLING")
    monkeypatch.setattr(nuke_worker, "CUSTOM_DOMAIN_TEARDOWN_TIMEOUT_SECONDS", 0)
    with patch.object(CustomDomainService, "teardown_for_infrastructure"), \
            pytest.raises(RuntimeError, match="stuck.example.com"):
        _teardown_custom_domains(_NukeContext(infra=infra, run=run))
    steps = [key for key, _fn, _resumable in _NukeContext.STEPS]
    assert steps.index("custom_domains") < steps.index("terraform_teardown") < steps.index("deployment_role")


def test_verify_lists_custom_domains_not_yet_disabled(make_nuke_run):
    from api.services.nuke_worker import _custom_domain_leftovers, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="cd-left")
    _domain(infra, "left.example.com", "DISABLING")
    _domain(infra, "gone.example.com", "DISABLED")
    assert [l["id"] for l in _custom_domain_leftovers(_NukeContext(infra=infra, run=run))] == ["left.example.com"]


def test_legacy_certificate_marks_mock_runs_simulated(make_nuke_run):
    """nuke_worker's own imports: a squash merge once dropped them while this function still used them."""
    from api.services.nuke_worker import _legacy_certificate

    _owner, infra, _env, run = make_nuke_run(name="cert-infra", is_mock=True)
    certificate = _legacy_certificate(infra, run)
    assert certificate["simulated"] is True and certificate["infrastructure_id"] == str(infra.id)


# ── the account itself decides "last Launchpad infrastructure" (not only Launchpad's database) ─────────

def _trust_role(*statements):
    iam = MagicMock()
    iam.get_role.return_value = {"Role": {"AssumeRolePolicyDocument": {"Statement": list(statements)}}}
    iam.list_attached_role_policies.return_value = {"AttachedPolicies": []}
    iam.list_role_policies.return_value = {"PolicyNames": []}
    return iam


def _keyless(host, *subjects):
    return {"Effect": "Allow", "Principal": {"Federated": f"arn:aws:iam::123456789012:oidc-provider/{host}"},
            "Action": "sts:AssumeRoleWithWebIdentity",
            "Condition": {"StringEquals": {f"{host}:aud": "sts.amazonaws.com", f"{host}:sub": list(subjects)}}}


def test_another_installs_subject_in_the_live_trust_policy_keeps_the_role_and_only_removes_ours(make_nuke_run):
    from api.services.nuke_worker import _manage_deployment_role, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    iam = _trust_role(_keyless("mine.example", f"infra:{infra.id}"), _keyless("other.example", "infra:someone-else"))
    ctx = _NukeContext(infra=infra, run=run)
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: _edge_or(
            {**_empty_state_clients(), "iam": iam}, service, region)):
        result = _manage_deployment_role(ctx)

    assert result["action"] == "kept"
    assert "names 1 other infrastructure" in result["reason"]
    iam.delete_role.assert_not_called()
    written = iam.update_assume_role_policy.call_args.kwargs["PolicyDocument"]
    assert str(infra.id) not in written and "infra:someone-else" in written


def test_a_trust_statement_not_bound_to_one_infrastructure_keeps_the_role(make_nuke_run):
    from api.services.nuke_worker import _manage_deployment_role, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    iam = _trust_role({"Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::999999999999:root"}, "Action": "sts:AssumeRole"})
    ctx = _NukeContext(infra=infra, run=run)
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: _edge_or(
            {**_empty_state_clients(), "iam": iam}, service, region)):
        result = _manage_deployment_role(ctx)

    assert result["action"] == "kept"
    iam.delete_role.assert_not_called()


def test_only_our_own_subject_in_the_trust_policy_is_the_last_infrastructure(make_nuke_run):
    from api.services.nuke_worker import _manage_deployment_role, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    iam = _trust_role(_keyless("mine.example", f"infra:{infra.id}"))
    ctx = _NukeContext(infra=infra, run=run)
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: _edge_or(
            {**_empty_state_clients(), "iam": iam}, service, region)):
        result = _manage_deployment_role(ctx)

    assert result["action"] == "deleted"
    iam.delete_role.assert_called_once_with(RoleName="LaunchpadDeploymentRole")


def test_an_unreadable_trust_policy_never_deletes_the_role(make_nuke_run):
    from api.services.nuke_worker import _manage_deployment_role, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    iam = MagicMock()
    iam.get_role.side_effect = ClientError({"Error": {"Code": "Throttling", "Message": "slow down"}}, "GetRole")
    ctx = _NukeContext(infra=infra, run=run)
    clients = {**_empty_state_clients(), "iam": iam}
    # The step fails and is retried; nothing was deleted.
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: _edge_or(clients, service, region)), \
            pytest.raises(ClientError):
        _manage_deployment_role(ctx)

    iam.delete_role.assert_not_called()


def test_state_for_another_infrastructure_in_the_bucket_keeps_the_backend(make_nuke_run):
    from api.services.nuke_worker import _manage_state_backend, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    clients = _empty_state_clients()
    clients["s3"].list_objects_v2.return_value = {"CommonPrefixes": [
        {"Prefix": f"infra/{infra.id}/"}, {"Prefix": "infra/01a2c030-250c-7ce7-b597-df79e344abf4/"}]}
    ctx = _NukeContext(infra=infra, run=run)
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: _edge_or(clients, service, region)):
        result = _manage_state_backend(ctx)

    clients["s3"].delete_bucket.assert_not_called()
    clients["dynamodb"].delete_table.assert_not_called()
    assert result["action"] == "kept" and "state for 1 other" in result["reason"]


def test_a_lock_row_of_another_infrastructure_keeps_the_backend(make_nuke_run):
    from api.services.nuke_worker import _manage_state_backend, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    clients = _empty_state_clients()
    clients["dynamodb"].get_paginator.return_value.paginate.return_value = [{"Items": [
        {"LockID": {"S": "launchpad-tf-state-123456789012-us-east-1/infra/other/terraform.tfstate-md5"}}]}]
    ctx = _NukeContext(infra=infra, run=run)
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: _edge_or(clients, service, region)):
        result = _manage_state_backend(ctx)

    clients["dynamodb"].delete_table.assert_not_called()
    assert result["action"] == "kept" and "lock table" in result["reason"]


def test_an_unreadable_state_bucket_keeps_the_backend(make_nuke_run):
    from api.services.nuke_worker import _manage_state_backend, _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    clients = _empty_state_clients()
    clients["s3"].list_objects_v2.side_effect = ClientError({"Error": {"Code": "InternalError", "Message": "x"}}, "ListObjectsV2")
    ctx = _NukeContext(infra=infra, run=run)
    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: _edge_or(clients, service, region)):
        result = _manage_state_backend(ctx)

    clients["s3"].delete_bucket.assert_not_called()
    assert result["action"] == "kept"


# ── verify: a resource that is going away is not a leftover ────────────────────────────────────────────

def _tombstone(ctx, arn, **clients):
    from api.cloud_providers.aws.teardown.nuke import _is_deleted_tombstone
    from api.services.nuke_worker import _NukeContext

    with patch.object(_NukeContext, "boto_client", lambda self, service, region=None: clients[service]):
        return _is_deleted_tombstone(ctx, arn)


def test_instances_shutting_down_or_terminated_are_not_leftovers(make_nuke_run):
    from api.services.nuke_worker import _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    ctx = _NukeContext(infra=infra, run=run)
    arn = "arn:aws:ec2:us-east-2:123456789012:instance/i-0abc"
    for state, expected in (("shutting-down", True), ("terminated", True), ("running", False), ("stopped", False)):
        ec2 = MagicMock()
        ec2.describe_instances.return_value = {"Reservations": [{"Instances": [{"State": {"Name": state}}]}]}
        assert _tombstone(ctx, arn, ec2=ec2) is expected, state


def test_a_volume_of_a_terminating_instance_is_not_a_leftover_but_a_free_volume_is(make_nuke_run):
    from api.services.nuke_worker import _NukeContext

    _owner, infra, _env, run = make_nuke_run(name="prod-infra")
    ctx = _NukeContext(infra=infra, run=run)
    arn = "arn:aws:ec2:us-east-2:123456789012:volume/vol-0abc"

    def volume(state, attachments):
        ec2 = MagicMock()
        ec2.describe_volumes.return_value = {"Volumes": [{"State": state, "Attachments": attachments}]}
        ec2.describe_instances.return_value = {"Reservations": [{"Instances": [{"State": {"Name": "shutting-down"}}]}]}
        return ec2

    assert _tombstone(ctx, arn, ec2=volume("deleting", [])) is True
    assert _tombstone(ctx, arn, ec2=volume("in-use", [{"InstanceId": "i-1", "DeleteOnTermination": True}])) is True
    assert _tombstone(ctx, arn, ec2=volume("in-use", [{"InstanceId": "i-1", "DeleteOnTermination": False}])) is False
    assert _tombstone(ctx, arn, ec2=volume("available", [])) is False

    gone = MagicMock()
    gone.describe_volumes.side_effect = ClientError({"Error": {"Code": "InvalidVolume.NotFound", "Message": "x"}}, "DescribeVolumes")
    assert _tombstone(ctx, arn, ec2=gone) is True
