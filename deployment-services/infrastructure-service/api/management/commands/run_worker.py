import concurrent.futures
import logging
import os
import signal
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import timedelta

from api.services.infra_queue import DB_LOCK_STALENESS_SECONDS
from api.services.worker_cert_recheck import (
    EKS_TLS_PATCH_TIMEOUT,
    _apply_eks_tls_for_issued_certs,
    check_pending_certificates,
)
from api.services.worker_lock_heartbeat import (
    LockHeartbeat,
    _close_db,
)
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from shared import kill_switch
from shared.observability.request_context import run_in_job_context

os.environ['DB_CONN_MAX_AGE'] = '0'

logger = logging.getLogger(__name__)

__all__ = (
    "EKS_TLS_PATCH_TIMEOUT",
    "Command",
    "_apply_eks_tls_for_issued_certs",
    "_refuse_hard_delete_for_live_dns",
    "check_pending_certificates",
    "dispatch_custom_domain_check",
    "ensure_infra_created_published",
    "reap_stuck_environments",
)


def _has_live_dns_state(infra_id) -> bool:
    from api.services.platform_dns.teardown import has_live_dns_state
    return has_live_dns_state(infra_id)


def _refuse_hard_delete_for_live_dns(infra_id) -> bool:
    if not _has_live_dns_state(infra_id):
        return False
    from api.services.platform_dns.producer import request_dns_reconcile
    try:
        request_dns_reconcile(infra_id, coalesce=False)
    except Exception:
        logger.warning(f"platform DNS reconcile request failed for {infra_id} (non-fatal)", exc_info=True)
    return True


def _publish_infra_deleted(user_id, infra_id):
    try:
        from api.messaging.producer.producer import infra_producer
        infra_producer.publish_infrastructure_deleted(user_id=user_id, infra_id=infra_id)
    except Exception:
        logger.exception(f"Failed to publish infrastructure.deleted for {infra_id}")


MAX_PROVISION_WORKERS = int(os.environ.get('INFRA_MAX_PROVISION_WORKERS', '5'))
MAX_DESTROY_WORKERS = int(os.environ.get('INFRA_MAX_DESTROY_WORKERS', '3'))
SHUTDOWN_TIMEOUT = int(os.environ.get('INFRA_SHUTDOWN_TIMEOUT', '300'))
PROVISION_PER_DESTROY = int(os.environ.get('INFRA_PROVISION_PER_DESTROY', '1'))
STUCK_THRESHOLD = max(int(os.environ.get('INFRA_STUCK_THRESHOLD_SECONDS', str(DB_LOCK_STALENESS_SECONDS))),
                      DB_LOCK_STALENESS_SECONDS)
REAP_INTERVAL = int(os.environ.get('INFRA_REAP_INTERVAL_SECONDS', '120'))
CERT_CHECK_INTERVAL_SECONDS = int(os.environ.get('INFRA_CERT_CHECK_INTERVAL_SECONDS', '30'))
CUSTOM_DOMAIN_CHECK_INTERVAL_SECONDS = int(os.environ.get('INFRA_CUSTOM_DOMAIN_CHECK_INTERVAL_SECONDS', '300'))
EXITED_EVENT_REPUBLISH_INTERVAL_SECONDS = int(os.environ.get('INFRA_EXITED_EVENT_REPUBLISH_INTERVAL_SECONDS', '900'))
# Repairs the Application mirror when application events go missing (0 disables).
APPLICATION_MIRROR_RECONCILE_INTERVAL_SECONDS = int(os.environ.get('INFRA_APPLICATION_MIRROR_RECONCILE_INTERVAL_SECONDS', '900'))
MAX_REAP_ATTEMPTS = int(os.environ.get('INFRA_MAX_REAP_ATTEMPTS', '5'))


def _inflight_nuke_run(infra_id):
    from api.models.nuke_run import NukeRun
    return NukeRun.objects.filter(
        infrastructure_id=infra_id, status__in=('PENDING', 'RUNNING'),
    ).order_by('-created_at').first()


def reap_stuck_environments(stale_threshold_seconds):

    from api.models.environment import Environment
    from api.services.infra_queue import InfraQueue
    from api.services.notification import NotificationService
    from api.services.terraform_worker import _capped_error
    from django.db.models import Q

    cutoff = timezone.now() - timedelta(seconds=stale_threshold_seconds)
    stuck = Environment.objects.filter(
        status__in=['PROVISIONING', 'UPDATING', 'DESTROYING'],
    ).filter(
        Q(locked_at__lt=cutoff) | Q(locked_at__isnull=True)
    ).select_related('infrastructure')

    reaped = 0
    for env in stuck:
        infra_id = str(env.infrastructure_id)
        if env.locked_at is None and InfraQueue.has_lock(infra_id):
            continue
        if InfraQueue.bump_reap_count(infra_id) > MAX_REAP_ATTEMPTS:
            if env.first_activated_at is not None and env.status != 'DESTROYING':
                park_status = 'ACTIVE'
                park_message = f"{env.status} update could not be recovered after {MAX_REAP_ATTEMPTS} attempts; environment returned to ACTIVE"
            else:
                park_status = 'ERROR'
                park_message = f"{env.status} abandoned after {MAX_REAP_ATTEMPTS} recovery attempts"
            logger.error(f"Reaper giving up on {infra_id} after {MAX_REAP_ATTEMPTS} attempts; parking in {park_status}")
            Environment.objects.filter(infrastructure_id=infra_id).update(
                status=park_status, locked_at=None, locked_by=None,
                error_message=_capped_error(park_message),
            )
            InfraQueue.release_lock(infra_id)
            InfraQueue.clear_reap_count(infra_id)
            nuke_run = _inflight_nuke_run(infra_id) if env.status == 'DESTROYING' else None
            if nuke_run:
                nuke_run.status = 'FAILED'
                nuke_run.finished_at = timezone.now()
                nuke_run.save(update_fields=['status', 'finished_at', 'updated_at'])
            try:
                infra = env.infrastructure
                notify = NotificationService.send_destroy_failure if env.status == 'DESTROYING' \
                    else NotificationService.send_provision_failure
                notify(str(infra.user_id), infra_id, infra.name,
                       f"{env.status.capitalize()} could not be recovered")
            except Exception:
                logger.exception(f"Failed to notify abandonment for {infra_id}")
            continue
        InfraQueue.release_lock(infra_id)
        if env.status == 'DESTROYING':
            if _inflight_nuke_run(infra_id):
                InfraQueue.enqueue_nuke(infra_id)
            else:
                InfraQueue.enqueue_destroy(infra_id)
        else:
            InfraQueue.enqueue_provision(infra_id)
        logger.warning(f"Reaper re-enqueued stuck {env.status} environment {infra_id}")
        reaped += 1
    return reaped


def ensure_infra_created_published(infra):
    if not infra.is_cloud_authenticated:
        return
    try:
        from api.messaging.producer.producer import infra_producer
        infra_producer.publish_infra_created(
            user_id=infra.user_id, infra_id=infra.id, name=infra.name,
            cloud_provider=infra.cloud_provider, compute_type=infra.compute_type,
            max_cpu=infra.max_cpu, max_memory=infra.max_memory,
            code=infra.code, is_cloud_authenticated=infra.is_cloud_authenticated, is_mock=infra.is_mock,
            metadata=infra.metadata or {}, organization_id=infra.organization_id, region=infra.region, provider_identity=infra.provider_identity,
        )
    except Exception:
        logger.exception(f"Failed to (re)publish infra.created for {infra.id}")


class Command(BaseCommand):
    help = 'Run the infrastructure provisioning worker'

    def handle(self, *args, **options):
        from api.models.environment import Environment
        from api.models.infrastructure import Infrastructure
        from api.services.infra_queue import InfraQueue
        from api.services.log_redaction import redact_provisioning_text
        from api.services.notification import NotificationService
        from api.services.terraform_worker import TerraformWorker, _capped_error
        from shared.enums.orchestrator import ComputeType

        worker_id = str(uuid.uuid4())[:8]
        running = True

        def _stop(sig, frame):
            nonlocal running
            logger.info(f"Worker {worker_id} shutting down...")
            running = False

        signal.signal(signal.SIGINT, _stop)
        signal.signal(signal.SIGTERM, _stop)

        provision_pool = ThreadPoolExecutor(max_workers=MAX_PROVISION_WORKERS, thread_name_prefix='provision')
        destroy_pool = ThreadPoolExecutor(max_workers=MAX_DESTROY_WORKERS, thread_name_prefix='destroy')
        custom_domain_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='custom-domain-check')
        custom_domain_future: Future | None = None
        custom_domain_check_started_at: float | None = None
        pending_futures: list[Future] = []

        logger.info(f"Infrastructure worker {worker_id} started "
                    f"(provision={MAX_PROVISION_WORKERS}, destroy={MAX_DESTROY_WORKERS})")

        recovery_lock_key = "infra:worker:recovery_lock"
        from api.services.infra_queue import PROVISION_QUEUE
        from api.services.infra_queue import _redis as _get_redis
        r = _get_redis()
        if r.set(recovery_lock_key, worker_id, nx=True, ex=60):
            try:
                from api.services.infra_queue import DESTROY_QUEUE
                for env in Environment.objects.filter(status__in=['PENDING', 'PROVISIONING', 'UPDATING']).select_related('infrastructure'):
                    infra_id_str = str(env.infrastructure_id)
                    InfraQueue.release_lock(infra_id_str)
                    already_queued = any(infra_id_str in item for item in r.lrange(PROVISION_QUEUE, 0, -1))
                    if not already_queued:
                        InfraQueue.enqueue_provision(infra_id_str)
                        logger.info(f"Re-enqueued provision for {infra_id_str}")

                for env in Environment.objects.filter(status='DESTROYING').select_related('infrastructure'):
                    infra_id_str = str(env.infrastructure_id)
                    InfraQueue.release_lock(infra_id_str)
                    InfraQueue.release_db_lock(infra_id_str)
                    already_queued = any(infra_id_str in item for item in r.lrange(DESTROY_QUEUE, 0, -1))
                    if not already_queued:
                        if _inflight_nuke_run(infra_id_str):
                            InfraQueue.enqueue_nuke(infra_id_str)
                            logger.info(f"Re-enqueued nuke for {infra_id_str}")
                        else:
                            InfraQueue.enqueue_destroy(infra_id_str)
                            logger.info(f"Re-enqueued destroy for {infra_id_str}")
            finally:
                if r.get(recovery_lock_key) == worker_id:
                    r.delete(recovery_lock_key)
        else:
            logger.info(f"Worker {worker_id} skipping recovery — another worker is handling it")

        def _notify_database_outcomes(infra, pending_dbs):
            if not pending_dbs:
                return
            from api.models.database import Database
            for db in Database.objects.filter(id__in=pending_dbs.keys()):
                was_delete = pending_dbs[str(db.id)] == 'DELETING'
                if db.status == 'DELETED':
                    NotificationService.send_database_delete_success(str(infra.user_id), str(infra.id), infra.name, db.name)
                elif db.status == 'ACTIVE':
                    NotificationService.send_database_create_success(str(infra.user_id), str(infra.id), infra.name, db.name)
                elif db.status == 'ERROR':
                    notify = NotificationService.send_database_delete_failure if was_delete \
                        else NotificationService.send_database_create_failure
                    notify(str(infra.user_id), str(infra.id), infra.name, db.error_message or 'Unknown error', db.name)

        def run_provision(infra_id, lock_token, retry_count=0):
            infra = None
            try:
                infra = Infrastructure.objects.get(id=infra_id)
                if infra.compute_type == ComputeType.EKS and not settings.EKS_ENABLED:
                    error_message = "EKS provisioning is disabled (EKS_ENABLED=false)"
                    logger.error(f"{error_message}; parking infra {infra_id} in ERROR")
                    Environment.objects.filter(infrastructure_id=infra_id).update(
                        status='ERROR', error_message=error_message,
                    )
                    InfraQueue.clear_reap_count(infra_id)
                    NotificationService.send_provision_failure(
                        str(infra.user_id), infra_id, infra.name, error_message)
                    return
                ensure_infra_created_published(infra)

                from api.models.database import Database
                pending_dbs = {
                    str(db_id): db_status for db_id, db_status in Database.objects.filter(
                        environment__infrastructure_id=infra_id,
                        status__in=['PENDING', 'PROVISIONING', 'DELETING'],
                    ).values_list('id', 'status')
                }

                TerraformWorker.provision(infra_id, retry_count=retry_count)
                env = Environment.objects.get(infrastructure_id=infra_id)
                _notify_database_outcomes(infra, pending_dbs)
                if env.status == 'ACTIVE':
                    InfraQueue.clear_reap_count(infra_id)
                    if not pending_dbs:
                        if env.error_message:
                            NotificationService.send_provision_failure(str(infra.user_id), infra_id, infra.name, env.error_message)
                        else:
                            NotificationService.send_provision_success(str(infra.user_id), infra_id, infra.name)
                elif env.status == 'ERROR' and not pending_dbs:
                    NotificationService.send_provision_failure(str(infra.user_id), infra_id, infra.name, env.error_message or 'Unknown error')
            except Exception as e:
                logger.error(f"Provision failed for {infra_id}: {redact_provisioning_text(str(e)).text}",
                             exc_info=False)
                if infra:
                    try:
                        NotificationService.send_provision_failure(str(infra.user_id), infra_id, infra.name, _capped_error(str(e)))
                    except Exception:  # noqa: S110 - best-effort notification, must not mask the original failure
                        pass
            finally:
                InfraQueue.release_db_lock(infra_id, lock_token)
                InfraQueue.release_lock(infra_id)
                _close_db()

        def run_destroy(infra_id, lock_token):
            infra = None
            try:
                TerraformWorker.destroy(infra_id)

                try:
                    infra = Infrastructure.objects.get(id=infra_id)
                except Infrastructure.DoesNotExist:
                    logger.warning(f"Infrastructure {infra_id} already deleted during destroy")
                    try:
                        deleted, _ = Environment.objects.filter(infrastructure_id=infra_id).delete()
                        if deleted:
                            logger.info(f"Cleaned up {deleted} orphaned Environment record(s) for {infra_id}")
                    except Exception:
                        logger.exception(f"Failed to clean up Environment for {infra_id}")
                    return

                try:
                    env = Environment.objects.get(infrastructure_id=infra_id)
                    if env.status == 'DESTROYED':
                        if _refuse_hard_delete_for_live_dns(infra_id):
                            logger.error(
                                f"Refusing to delete DB records for {infra_id}: platform "
                                "DNS records are still live; leaving DESTROYED for the "
                                "next teardown pass to clear them"
                            )
                            return
                        InfraQueue.clear_reap_count(infra_id)
                        NotificationService.send_destroy_success(str(infra.user_id), infra_id, infra.name)
                        user_id = infra.user_id
                        with transaction.atomic():
                            env.delete()
                            infra.delete()
                        logger.info(f"Deleted DB records for {infra_id}")
                        _publish_infra_deleted(user_id, infra_id)
                    else:
                        NotificationService.send_destroy_failure(str(infra.user_id), infra_id, infra.name, env.error_message or 'Unknown error')
                except Environment.DoesNotExist:
                    if _refuse_hard_delete_for_live_dns(infra_id):
                        logger.error(
                            f"Refusing to delete Infrastructure {infra_id}: platform DNS "
                            "records are still live"
                        )
                        return
                    NotificationService.send_destroy_success(str(infra.user_id), infra_id, infra.name)
                    user_id = infra.user_id
                    with transaction.atomic():
                        infra.delete()
                    logger.info(f"Deleted DB records for {infra_id}")
                    _publish_infra_deleted(user_id, infra_id)
            except Exception as e:
                logger.error(f"Destroy failed for {infra_id}: {redact_provisioning_text(str(e)).text}",
                             exc_info=False)
                if infra:
                    try:
                        NotificationService.send_destroy_failure(str(infra.user_id), infra_id, infra.name, _capped_error(str(e)))
                    except Exception:  # noqa: S110 - best-effort notification, must not mask the original failure
                        pass
            finally:
                InfraQueue.release_db_lock(infra_id, lock_token)
                InfraQueue.release_lock(infra_id)
                _close_db()

        def run_nuke(infra_id, lock_token):
            from api.services.nuke_worker import NukeWorker
            try:
                NukeWorker.run(infra_id)
            except Exception:
                logger.exception(f"Unhandled exception running nuke for {infra_id}")
            finally:
                InfraQueue.release_db_lock(infra_id, lock_token)
                InfraQueue.release_lock(infra_id)
                _close_db()

        def _new_lock_token():
            return f"{worker_id}:{uuid.uuid4().hex[:8]}"

        def run_custom_domain_checks():
            from api.services.custom_domain_service import CustomDomainService
            try:
                service = CustomDomainService()
                service.sweep_expired_claims()
                service.revalidate_validated_domains()
                service.sweep_stuck_disabling()
            finally:
                _close_db()

        def dispatch_provision():
            if kill_switch.is_paused():
                time.sleep(5)
                return False
            job = InfraQueue.dequeue_provision(timeout=1)
            if not job:
                return False
            infra_id = job['infra_id']
            retry_count = job.get('retry_count', 0)
            lock_token = _new_lock_token()
            if not InfraQueue.acquire_db_lock(infra_id, lock_token):
                logger.warning(f"Could not acquire lock for {infra_id}, re-enqueueing")
                InfraQueue.enqueue_provision(infra_id, retry_count=retry_count)
                return False
            heartbeat = LockHeartbeat(infra_id, lock_token)
            heartbeat.start()
            try:
                future: Future = provision_pool.submit(run_in_job_context, job, run_provision, infra_id, lock_token, retry_count)
                future.add_done_callback(lambda f: (heartbeat.stop(), _log_future_exception(f, infra_id, 'provision')))
                pending_futures.append(future)
                return True
            except Exception:
                heartbeat.stop()
                InfraQueue.release_db_lock(infra_id, lock_token)
                InfraQueue.release_lock(infra_id)
                logger.exception(f"Failed to submit provision job for {infra_id}")
                raise

        def dispatch_destroy():
            job = InfraQueue.dequeue_destroy(timeout=0)
            if not job:
                return False
            infra_id = job['infra_id']
            is_nuke = job.get('action') == 'nuke'
            requeue = InfraQueue.enqueue_nuke if is_nuke else InfraQueue.enqueue_destroy
            job_fn = run_nuke if is_nuke else run_destroy
            op_name = 'nuke' if is_nuke else 'destroy'

            lock_token = _new_lock_token()
            if not InfraQueue.acquire_db_lock(infra_id, lock_token):
                logger.warning(f"Could not acquire {op_name} lock for {infra_id}, re-enqueueing")
                requeue(infra_id)
                return False
            heartbeat = LockHeartbeat(infra_id, lock_token)
            heartbeat.start()
            try:
                future: Future = destroy_pool.submit(run_in_job_context, job, job_fn, infra_id, lock_token)
                future.add_done_callback(lambda f: (heartbeat.stop(), _log_future_exception(f, infra_id, op_name)))
                pending_futures.append(future)
                return True
            except Exception:
                heartbeat.stop()
                InfraQueue.release_db_lock(infra_id, lock_token)
                InfraQueue.release_lock(infra_id)
                logger.exception(f"Failed to submit destroy job for {infra_id}")
                raise

        reap_lock_key = "infra:worker:reap_lock"
        cert_check_lock_key = "infra:worker:cert_check_lock"
        custom_domain_check_lock_key = "infra:worker:custom_domain_check_lock"
        exited_republish_lock_key = "infra:worker:exited_republish_lock"
        ttl_sweep_lock_key = "infra:worker:ttl_sweep_lock"
        mirror_reconcile_lock_key = "infra:worker:application_mirror_reconcile_lock"
        provision_counter = 0
        last_reap = time.monotonic()
        last_cert_check = time.monotonic()
        last_custom_domain_check = time.monotonic()
        last_exited_republish = 0.0
        last_ttl_sweep = 0.0
        last_mirror_reconcile = time.monotonic()
        while running:
            try:
                if time.monotonic() - last_reap >= REAP_INTERVAL:
                    last_reap = time.monotonic()
                    if r.set(reap_lock_key, worker_id, nx=True, ex=max(REAP_INTERVAL - 5, 10)):
                        try:
                            reap_stuck_environments(STUCK_THRESHOLD)
                        except Exception:
                            logger.exception("Reaper sweep failed")

                if time.monotonic() - last_cert_check >= CERT_CHECK_INTERVAL_SECONDS:
                    last_cert_check = time.monotonic()
                    if r.set(cert_check_lock_key, worker_id, nx=True, ex=max(CERT_CHECK_INTERVAL_SECONDS - 5, 10)):
                        try:
                            check_pending_certificates()
                        except Exception:
                            logger.exception("TLS certificate re-check sweep failed")

                if time.monotonic() - last_custom_domain_check >= CUSTOM_DOMAIN_CHECK_INTERVAL_SECONDS:
                    last_custom_domain_check = time.monotonic()
                    custom_domain_future, custom_domain_check_started_at = dispatch_custom_domain_check(
                        redis_client=r,
                        lock_key=custom_domain_check_lock_key,
                        interval_seconds=CUSTOM_DOMAIN_CHECK_INTERVAL_SECONDS,
                        pool=custom_domain_pool,
                        task_fn=run_custom_domain_checks,
                        worker_id=worker_id,
                        previous_future=custom_domain_future,
                        previous_started_at=custom_domain_check_started_at,
                    )

                if time.monotonic() - last_ttl_sweep >= settings.TTL_CHECK_INTERVAL_SECONDS:
                    last_ttl_sweep = time.monotonic()
                    if r.set(ttl_sweep_lock_key, worker_id, nx=True, ex=max(settings.TTL_CHECK_INTERVAL_SECONDS - 5, 10)):
                        try:
                            from api.services.ttl import sweep as ttl_sweep
                            ttl_sweep()
                        except Exception:
                            logger.exception("Trial (TTL) sweep failed")

                if time.monotonic() - last_exited_republish >= EXITED_EVENT_REPUBLISH_INTERVAL_SECONDS:
                    last_exited_republish = time.monotonic()
                    if r.set(exited_republish_lock_key, worker_id, nx=True, ex=max(EXITED_EVENT_REPUBLISH_INTERVAL_SECONDS - 5, 10)):
                        try:
                            from api.services.exit_republish import (
                                republish_all_exited_infrastructures,
                            )
                            republish_all_exited_infrastructures()
                        except Exception:
                            logger.exception("Exited-event republish tick failed")

                if (APPLICATION_MIRROR_RECONCILE_INTERVAL_SECONDS > 0
                        and time.monotonic() - last_mirror_reconcile >= APPLICATION_MIRROR_RECONCILE_INTERVAL_SECONDS):
                    last_mirror_reconcile = time.monotonic()
                    lock_ttl = max(APPLICATION_MIRROR_RECONCILE_INTERVAL_SECONDS - 5, 10)
                    if r.set(mirror_reconcile_lock_key, worker_id, nx=True, ex=lock_ttl):
                        try:
                            from api.services import application_mirror
                            application_mirror.reconcile()
                        except Exception:
                            logger.exception("Application mirror reconcile tick failed")

                had_destroy = dispatch_destroy()
                if had_destroy:
                    provision_counter = 0
                    continue

                if dispatch_provision():
                    provision_counter += 1
                else:
                    time.sleep(1)
            except Exception as e:
                from redis.exceptions import TimeoutError as RedisTimeout
                if isinstance(e, (TimeoutError, RedisTimeout)):
                    logger.warning(f"Redis timeout in worker loop, continuing: {e}")
                else:
                    logger.exception("Worker loop error")
                _close_db()

        logger.info("Waiting for in-flight jobs to complete...")
        provision_pool.shutdown(wait=False)
        destroy_pool.shutdown(wait=False)
        custom_domain_pool.shutdown(wait=False)

        _, not_done = concurrent.futures.wait(pending_futures, timeout=SHUTDOWN_TIMEOUT)
        if not_done:
            logger.warning(f"Shutdown timeout reached, {len(not_done)} job(s) may be interrupted")
        logger.info(f"Worker {worker_id} stopped")


def _log_future_exception(future: Future, infra_id: str, op: str):
    exc = future.exception()
    if exc:
        logger.error(f"Unhandled exception in {op} task for {infra_id}: {exc}", exc_info=exc)


def _log_custom_domain_check_exception(future: Future):
    exc = future.exception()
    if exc:
        logger.error("Unhandled exception in custom-domain re-validation/sweep task: %s", exc, exc_info=exc)


def dispatch_custom_domain_check(*, redis_client, lock_key, interval_seconds, pool, task_fn,
                                  worker_id, previous_future, previous_started_at,
                                  now_fn=time.monotonic):
    if previous_future is not None and not previous_future.done():
        logger.warning(
            "custom-domain re-validation/sweep still running from a "
            "previous tick (started %.0fs ago) — skipping this tick "
            "rather than waiting on it",
            now_fn() - previous_started_at,
        )
        return previous_future, previous_started_at

    if not redis_client.set(lock_key, worker_id, nx=True, ex=max(interval_seconds - 5, 10)):
        return previous_future, previous_started_at

    started_at = now_fn()
    future = pool.submit(task_fn)
    future.add_done_callback(_log_custom_domain_check_exception)
    return future, started_at
