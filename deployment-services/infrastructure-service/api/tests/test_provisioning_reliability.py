import json
import uuid
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from django.utils import timezone


@pytest.fixture
def make_infra(db):
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    def _make(*, is_cloud_authenticated=False):
        user = User.objects.create(
            id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@e.io", user_name="u", role="super_admin"
        )
        return Infrastructure.objects.create(
            user=user, name=f"i-{uuid.uuid4()}", cloud_provider="aws",
            max_cpu=1024, max_memory=512, code="123456789012",
            is_cloud_authenticated=is_cloud_authenticated,
        )

    return _make


@pytest.fixture
def make_env(make_infra):
    from api.models.environment import Environment

    def _make(*, status, locked_at="unset", is_cloud_authenticated=False, first_activated_at=None):
        infra = make_infra(is_cloud_authenticated=is_cloud_authenticated)
        env = Environment.objects.create(
            infrastructure=infra, status=status, first_activated_at=first_activated_at
        )
        if locked_at != "unset":
            env.locked_at = locked_at
            env.locked_by = "old-worker"
            env.save(update_fields=["locked_at", "locked_by"])
        return env

    return _make


# ---- #1 stuck-provision reaper ----

def _reap(threshold, reap_count=1, has_lock=False):
    from api.management.commands.run_worker import reap_stuck_environments

    with patch("api.services.infra_queue.InfraQueue") as Q:
        Q.bump_reap_count.return_value = reap_count
        Q.has_lock.return_value = has_lock
        count = reap_stuck_environments(threshold)
    return count, Q


@pytest.mark.django_db
def test_reaper_reenqueues_stale_provisioning(make_env):
    env = make_env(status="PROVISIONING", locked_at=timezone.now() - timedelta(hours=2))
    count, Q = _reap(3600)
    assert count == 1
    Q.enqueue_provision.assert_called_once_with(str(env.infrastructure_id))


@pytest.mark.django_db
def test_reaper_reenqueues_null_lock_when_dedup_key_gone(make_env):
    env = make_env(status="PROVISIONING", locked_at=None)
    count, Q = _reap(3600, has_lock=False)
    assert count == 1
    Q.enqueue_provision.assert_called_once_with(str(env.infrastructure_id))


@pytest.mark.django_db
def test_reaper_ignores_null_lock_while_dedup_key_present(make_env):
    # Models delete_infrastructure: env set DESTROYING with no DB lock but its dedup key still set.
    # updated_at is NOT aged here (save(update_fields=['status']) never bumps it) — the reaper must
    # rely on the Redis key, not the timestamp, or it would duplicate this queued destroy.
    env = make_env(status="ACTIVE")
    env.status = "DESTROYING"
    env.save(update_fields=["status"])
    count, Q = _reap(3600, has_lock=True)
    assert count == 0
    Q.enqueue_destroy.assert_not_called()
    Q.bump_reap_count.assert_not_called()


@pytest.mark.django_db
def test_reaper_leaves_freshly_locked_provisioning_alone(make_env):
    make_env(status="PROVISIONING", locked_at=timezone.now())
    count, Q = _reap(3600)
    assert count == 0
    Q.enqueue_provision.assert_not_called()


@pytest.mark.django_db
def test_reaper_never_touches_pending(make_env):
    make_env(status="PENDING", locked_at=None)
    count, _Q = _reap(3600)
    assert count == 0


@pytest.mark.django_db
def test_reaper_reenqueues_stale_destroying_via_destroy_queue(make_env):
    env = make_env(status="DESTROYING", locked_at=timezone.now() - timedelta(hours=2))
    count, Q = _reap(3600)
    assert count == 1
    Q.enqueue_destroy.assert_called_once_with(str(env.infrastructure_id))
    Q.enqueue_provision.assert_not_called()


@pytest.mark.django_db
def test_reaper_parks_poison_job_in_error_after_max_attempts(make_env):
    env = make_env(status="PROVISIONING", locked_at=timezone.now() - timedelta(hours=2))
    with patch("api.services.notification.NotificationService"):
        count, Q = _reap(3600, reap_count=99)
    assert count == 0
    Q.enqueue_provision.assert_not_called()
    env.refresh_from_db()
    assert env.status == "ERROR"


@pytest.mark.django_db
def test_reaper_parks_previously_activated_env_back_in_active(make_env):
    # A failed in-place update still has live resources serving traffic; parking it in
    # ERROR would misreport a working environment as dead.
    env = make_env(
        status="UPDATING", locked_at=timezone.now() - timedelta(hours=2),
        first_activated_at=timezone.now() - timedelta(days=7),
    )
    with patch("api.services.notification.NotificationService"):
        count, Q = _reap(3600, reap_count=99)
    assert count == 0
    Q.enqueue_provision.assert_not_called()
    env.refresh_from_db()
    assert env.status == "ACTIVE"
    assert "returned to ACTIVE" in env.error_message


@pytest.mark.django_db
def test_reaper_parks_stuck_destroy_in_error_not_active(make_env):
    # A stuck DESTROYING run may have already torn down some resources — it must never
    # be reported ACTIVE even though the environment was live before the destroy began.
    env = make_env(
        status="DESTROYING", locked_at=timezone.now() - timedelta(hours=2),
        first_activated_at=timezone.now() - timedelta(days=7),
    )
    with patch("api.services.notification.NotificationService") as N:
        count, _ = _reap(3600, reap_count=99)
    assert count == 0
    env.refresh_from_db()
    assert env.status == "ERROR"
    N.send_destroy_failure.assert_called_once()
    N.send_provision_failure.assert_not_called()


@pytest.mark.django_db
def test_reaper_reenqueues_stale_updating(make_env):
    env = make_env(status="UPDATING", locked_at=timezone.now() - timedelta(hours=2))
    count, Q = _reap(3600)
    assert count == 1
    Q.enqueue_provision.assert_called_once_with(str(env.infrastructure_id))
    Q.enqueue_destroy.assert_not_called()


# ---- startup recovery ----

class _RecoveryDone(Exception):
    """Raised from the recovery block's finally to stop handle() before its worker loop."""


def _startup_recovery():
    from api.management.commands.run_worker import Command

    r = MagicMock()
    r.set.return_value = True
    r.lrange.return_value = []
    r.get.side_effect = _RecoveryDone
    with patch("api.services.infra_queue._redis", return_value=r), \
            patch("api.services.infra_queue.InfraQueue") as Q, \
            patch("api.management.commands.run_worker.signal.signal"), \
            pytest.raises(_RecoveryDone):
        Command().handle()
    return Q


@pytest.mark.django_db
def test_startup_recovery_reenqueues_updating(make_env):
    env = make_env(status="UPDATING")
    Q = _startup_recovery()
    Q.enqueue_provision.assert_called_once_with(str(env.infrastructure_id))


@pytest.mark.django_db
def test_startup_recovery_ignores_active(make_env):
    make_env(status="ACTIVE")
    Q = _startup_recovery()
    Q.enqueue_provision.assert_not_called()
    Q.enqueue_destroy.assert_not_called()


# ---- DB lock ownership (heartbeat + release) ----

@pytest.mark.django_db
def test_refresh_db_lock_only_when_owner(make_env):
    from api.services.infra_queue import InfraQueue

    env = make_env(status="PROVISIONING")
    infra_id = str(env.infrastructure_id)
    assert InfraQueue.acquire_db_lock(infra_id, "worker-a")
    assert InfraQueue.refresh_db_lock(infra_id, "worker-b") is False
    assert InfraQueue.refresh_db_lock(infra_id, "worker-a") is True
    env.refresh_from_db()
    assert env.locked_by == "worker-a"


@pytest.mark.django_db
def test_release_db_lock_is_owner_scoped(make_env):
    from api.services.infra_queue import InfraQueue

    env = make_env(status="PROVISIONING")
    infra_id = str(env.infrastructure_id)
    InfraQueue.acquire_db_lock(infra_id, "worker-a")

    InfraQueue.release_db_lock(infra_id, "worker-b")
    env.refresh_from_db()
    assert env.locked_by == "worker-a"

    InfraQueue.release_db_lock(infra_id, "worker-a")
    env.refresh_from_db()
    assert env.locked_by is None


# ---- #3 destroy-enqueue dedup ----

def test_enqueue_destroy_dedups_on_shared_lock():
    from api.services import infra_queue

    r = MagicMock()
    r.exists.side_effect = [False, True]
    with patch.object(infra_queue, "_redis", return_value=r):
        first = infra_queue.InfraQueue.enqueue_destroy("infra-x")
        second = infra_queue.InfraQueue.enqueue_destroy("infra-x")
    assert first is True and second is False
    assert r.rpush.call_count == 1
    r.setex.assert_called_once()


# ---- #4 self-heal infra.created republish ----

@pytest.mark.django_db
def test_republishes_infra_created_when_authenticated(make_infra):
    from api.management.commands.run_worker import ensure_infra_created_published

    infra = make_infra(is_cloud_authenticated=True)
    with patch("api.messaging.producer.producer.infra_producer") as producer:
        ensure_infra_created_published(infra)
    producer.publish_infra_created.assert_called_once()


@pytest.mark.django_db
def test_does_not_republish_when_not_authenticated(make_infra):
    from api.management.commands.run_worker import ensure_infra_created_published

    infra = make_infra(is_cloud_authenticated=False)
    with patch("api.messaging.producer.producer.infra_producer") as producer:
        ensure_infra_created_published(infra)
    producer.publish_infra_created.assert_not_called()


# ---- #2 onboarding-token reissue ----

@pytest.mark.django_db
def test_reissue_token_for_unonboarded_infra(make_infra):
    from api.services.infrastructure import InfrastructureService

    infra = make_infra(is_cloud_authenticated=False)
    result = InfrastructureService().reissue_onboarding_token(user_id=infra.user_id, infra_id=infra.id)
    assert result["onboarding_token"]
    infra.refresh_from_db()
    assert infra.onboarding_token_hash and infra.onboarding_token_used_at is None


@pytest.mark.django_db
def test_reissue_token_rejected_after_onboarding(make_infra):
    from api.services.infrastructure import InfrastructureService

    infra = make_infra(is_cloud_authenticated=True)
    with pytest.raises(ValueError):
        InfrastructureService().reissue_onboarding_token(user_id=infra.user_id, infra_id=infra.id)


@pytest.mark.django_db
def test_reissue_token_denied_for_non_owner(make_infra):
    from api.models.user import User
    from api.services.infrastructure import InfrastructureService

    infra = make_infra(is_cloud_authenticated=False)
    outsider = User.objects.create(
        id=uuid.uuid4(), email=f"x-{uuid.uuid4()}@e.io", user_name="x", role="super_admin"
    )
    infra.invited_users.add(outsider)
    with pytest.raises(PermissionError):
        InfrastructureService().reissue_onboarding_token(user_id=outsider.id, infra_id=infra.id)


# ---- #2 reissue endpoint (HTTP layer) ----

def _reissue(infra, user):
    from api.views.infrastructure import infrastructure_reissue_token
    from rest_framework.test import APIRequestFactory, force_authenticate

    request = APIRequestFactory().post(f"/api/v1/infrastructures/{infra.id}/reissue-token/")
    force_authenticate(request, user=user)
    return infrastructure_reissue_token(request, infra_id=str(infra.id))


@pytest.mark.django_db
def test_reissue_endpoint_returns_200_and_token_for_owner(make_infra):
    infra = make_infra(is_cloud_authenticated=False)
    response = _reissue(infra, infra.user)
    assert response.status_code == 200
    assert response.data["onboarding_token"]


@pytest.mark.django_db
def test_reissue_endpoint_returns_409_when_onboarded(make_infra):
    infra = make_infra(is_cloud_authenticated=True)
    response = _reissue(infra, infra.user)
    assert response.status_code == 409


@pytest.mark.django_db
def test_reissue_endpoint_returns_403_for_invited_member(make_infra):
    from api.models.user import User

    infra = make_infra(is_cloud_authenticated=False)
    member = User.objects.create(
        id=uuid.uuid4(), email=f"m-{uuid.uuid4()}@e.io", user_name="m", role="super_admin"
    )
    infra.invited_users.add(member)
    response = _reissue(infra, member)
    assert response.status_code == 403


@pytest.mark.django_db
def test_reissue_endpoint_returns_404_for_non_member(make_infra):
    from api.models.user import User

    infra = make_infra(is_cloud_authenticated=False)
    outsider = User.objects.create(
        id=uuid.uuid4(), email=f"o-{uuid.uuid4()}@e.io", user_name="o", role="super_admin"
    )
    response = _reissue(infra, outsider)
    assert response.status_code == 404


# ---- transient-retry counter carried through the Redis job payload ----

class _FakeQueueRedis:
    """Stand-in for the one redis-py surface InfraQueue.enqueue_provision uses — no
    fakeredis dependency exists in this codebase (see test_rate_budget.py)."""

    def __init__(self):
        self.pushed = None

    def exists(self, key):
        return False

    def rpush(self, queue, payload):
        self.pushed = json.loads(payload)

    def setex(self, key, ttl, value):
        pass


def test_enqueue_provision_carries_retry_count_in_job_payload():
    from api.services.infra_queue import InfraQueue

    fake = _FakeQueueRedis()
    with patch("api.services.infra_queue._redis", return_value=fake):
        InfraQueue.enqueue_provision("infra-1", retry_count=2)
    assert fake.pushed["retry_count"] == 2


def test_enqueue_provision_defaults_retry_count_to_zero():
    """Every existing caller that doesn't pass retry_count enqueues a fresh attempt —
    and a job consumed from a queue that predates this field reads back as 0 too
    (see dispatch_provision's `job.get('retry_count', 0)` below)."""
    from api.services.infra_queue import InfraQueue

    fake = _FakeQueueRedis()
    with patch("api.services.infra_queue._redis", return_value=fake):
        InfraQueue.enqueue_provision("infra-1")
    assert fake.pushed["retry_count"] == 0


def test_retry_count_wired_through_dispatch_and_run_provision():
    """dispatch_provision/run_provision are closures inside the management command and
    cannot be driven in isolation (see test_run_worker_never_emails_a_raw_exception_string
    in test_terraform_worker_redaction.py); hold the wiring invariant at the source so a
    future edit can't silently drop the retry counter back to 0."""
    from api.management.commands import run_worker

    source = Path(run_worker.__file__).read_text()
    assert "retry_count = job.get('retry_count', 0)" in source
    assert "provision_pool.submit(run_in_job_context, job, run_provision, infra_id, lock_token, retry_count)" in source
    assert "def run_provision(infra_id, lock_token, retry_count=0):" in source
    assert "TerraformWorker.provision(infra_id, retry_count=retry_count)" in source
    # The lock-acquire-failure requeue must preserve the count, not reset it — it isn't
    # a provisioning attempt at all, just a wait for the lock.
    assert "InfraQueue.enqueue_provision(infra_id, retry_count=retry_count)" in source
