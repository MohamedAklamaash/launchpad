import logging
import os
import queue
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from aws.github_source import SourceFetchError
from aws.platform_builder import BuildError
from django.core.management.base import BaseCommand
from django.db import connections

from api.services.application_deployment_service import BuildLimitExceeded

os.environ['DB_CONN_MAX_AGE'] = '0'

logger = logging.getLogger(__name__)

MAX_INFRA_WORKERS = int(os.environ.get('DEPLOYMENT_MAX_INFRA_WORKERS', '10'))


def _close_db():
    for conn in connections.all():
        conn.close()


def execute_deploy_job(app_id, job):
    """The database/AWS-touching part of a deploy job, pulled out of the worker's nested
    closures so it can be exercised directly in tests without running the whole command
    loop."""
    from api.repositories.application import ApplicationRepository
    from api.services.application_deployment_service import ApplicationDeploymentService
    from api.services.deployment_queue import DeploymentQueue

    app = ApplicationRepository().get_by_id(app_id)
    if not app:
        logger.error(f"Application {app_id} not found")
        DeploymentQueue.ack_job(job)
        return

    # H2: a job queued before "Complete Exit" must not run after — re-check the freshly
    # read row's infrastructure (the read-model mirror, kept current by
    # InfraExitedEventConsumer) at dequeue time, the same shape as the auto_deploy_paused
    # re-check just below.
    if app.infrastructure.exited_at is not None:
        logger.info(f"Skipping deploy for {app_id}: infrastructure has exited")
        DeploymentQueue.ack_job(job)
        return

    # A rollback pins the app to a known-good deploy by setting auto_deploy_paused, but the
    # webhook checks that flag before enqueueing — a job already queued (or racing the
    # enqueue) when the pin lands would otherwise still run and silently undo the rollback.
    # Re-checking the freshly-read row here, for webhook-sourced jobs only, closes that race.
    if job.get('source') == 'webhook' and app.auto_deploy_paused:
        logger.info(f"Skipping webhook-triggered deploy for {app_id}: auto-deploy is paused")
        DeploymentQueue.ack_job(job)
        return

    url = ApplicationDeploymentService().deploy_application(app)
    logger.info(f"Deployed {app_id} at {url}")
    DeploymentQueue.ack_job(job)


def settle_deploy_job(app_id, job):
    """Run a deploy job and decide its fate: ack deterministic failures (already recorded
    on the Application and in deploy history), nack anything else for a retry."""
    from api.services.deployment_queue import DeploymentQueue

    try:
        execute_deploy_job(app_id, job)
    except BuildLimitExceeded as e:
        # Not retried: the refusal is already recorded on the deployment, and a
        # retry would charge the build budget again (F7 ticket 7).
        logger.warning(f"Deploy for {app_id} refused by a build limit: {e}")
        DeploymentQueue.ack_job(job)
    except (BuildError, SourceFetchError) as e:
        # Deterministic: the same commit fails the same way, and the failed
        # deployment is already recorded. A retry only repeats the build.
        logger.warning(f"Deploy for {app_id} failed without retry: {e}")
        DeploymentQueue.ack_job(job)
    except Exception:
        logger.exception(f"Deployment failed for {app_id}")
        DeploymentQueue.nack_job(job)


def execute_rollback_job(app_id, job):
    """The database/AWS-touching part of a rollback job. See `execute_deploy_job`."""
    from api.models.deployment import Deployment
    from api.repositories.application import ApplicationRepository
    from api.services.application_deployment_service import ApplicationDeploymentService
    from api.services.deployment_queue import DeploymentQueue

    app = ApplicationRepository().get_by_id(app_id)
    if not app:
        logger.error(f"Application {app_id} not found")
        DeploymentQueue.ack_job(job)
        return

    # H2: same re-check as execute_deploy_job — a rollback queued before exit must not
    # run after.
    if app.infrastructure.exited_at is not None:
        logger.info(f"Skipping rollback for {app_id}: infrastructure has exited")
        DeploymentQueue.ack_job(job)
        return

    try:
        # Only a resolved-SHA row is a real rollback target — see RollbackService._get_target.
        # The API already filters on this, but the worker re-reads the row itself and must
        # not trust that a job sitting in Redis still points at something addressable.
        target = Deployment.objects.get(
            id=job.get('deployment_id'), application_id=app_id, status=Deployment.STATUS_SUCCEEDED,
            tag_source=Deployment.TAG_SOURCE_RESOLVED_SHA,
        )
    except Deployment.DoesNotExist:
        logger.error(f"Rollback target {job.get('deployment_id')} not found for app {app_id}")
        DeploymentQueue.ack_job(job)
        return

    url = ApplicationDeploymentService().rollback_application(app, target)
    logger.info(f"Rolled back {app_id} to deployment {target.id} at {url}")
    DeploymentQueue.ack_job(job)


def execute_wake_job(app_id, job):
    """Finish a wake started by ApplicationSleepService.wake_application: wait for the
    restored ECS service to become stable and healthy, then mark the app ACTIVE (or FAILED
    on timeout). See execute_deploy_job for the H2 re-check this mirrors.

    Unlike deploy/rollback, a failure here is terminal rather than retried — ack_job runs
    regardless of outcome. complete_wake already records the FAILED status and a sanitized
    error_message itself, so a retry would just re-run the same wait against a service that
    is (most likely) going to time out the same way again, holding the infra's worker
    thread for no benefit. The app is no longer `is_sleeping` at this point, so recovery is
    a normal redeploy/retry, not another wake."""
    from api.repositories.application import ApplicationRepository
    from api.services.application_sleep_service import ApplicationSleepService
    from api.services.deployment_queue import DeploymentQueue

    app = ApplicationRepository().get_by_id(app_id)
    if not app:
        logger.error(f"Application {app_id} not found")
        DeploymentQueue.ack_job(job)
        return

    try:
        ApplicationSleepService().complete_wake(app)
    except Exception:
        logger.exception(f"Wake completion failed for {app_id}")
    DeploymentQueue.ack_job(job)


class Command(BaseCommand):
    help = 'Run the deployment worker'

    def handle(self, *args, **options):
        from api.repositories.application import ApplicationRepository
        from api.services.application_cleanup_service import ApplicationCleanupService
        from api.services.deployment_lock import DeploymentLock
        from api.services.deployment_queue import DeploymentQueue

        worker_id = str(uuid.uuid4())[:8]
        logger.info(f"Starting deployment worker {worker_id} (max {MAX_INFRA_WORKERS} parallel infrastructures)")

        # Recover any jobs that were in-flight when the previous worker crashed.
        # Fail startup if recovery fails — don't run with unknown queue state.
        try:
            recovered = DeploymentQueue.recover_processing_jobs()
            logger.info(f"Startup: recovered {recovered} in-flight job(s) from processing queue")
        except Exception as e:
            logger.critical(f"CRITICAL: Failed to recover processing jobs on startup: {e}")
            raise

        # Each infra gets its own queue + a single dedicated thread draining it.
        infra_queues: dict[str, queue.Queue] = {}
        infra_queues_lock = threading.Lock()
        executor = ThreadPoolExecutor(max_workers=MAX_INFRA_WORKERS, thread_name_prefix='infra-worker')

        # Apps this worker has taken but not finished — includes jobs still waiting in an in-memory
        # infra queue (no deploy lock yet). The reaper consults this so it never re-queues a job we
        # already own into a duplicate deploy.
        claimed_apps: set = set()
        claimed_apps_lock = threading.Lock()

        def _claim(app_id):
            with claimed_apps_lock:
                claimed_apps.add(app_id)

        def _unclaim(app_id):
            with claimed_apps_lock:
                claimed_apps.discard(app_id)

        def _is_claimed(app_id):
            with claimed_apps_lock:
                return app_id in claimed_apps

        def run_deploy(app_id, job):
            lock = DeploymentLock()
            if not lock.acquire(app_id, worker_id):
                # Another worker holds the lock. Leave the job in the processing queue —
                # the reaper re-queues it once that worker releases (or its lock expires).
                logger.warning(f"App {app_id} already locked, leaving in processing queue for retry")
                _unclaim(app_id)
                return
            try:
                settle_deploy_job(app_id, job)
            finally:
                lock.release(app_id, worker_id)
                _unclaim(app_id)
                _close_db()

        def run_rollback(app_id, job):
            lock = DeploymentLock()
            if not lock.acquire(app_id, worker_id):
                logger.warning(f"App {app_id} already locked, leaving in processing queue for retry")
                _unclaim(app_id)
                return
            try:
                execute_rollback_job(app_id, job)
            except ValueError:
                # Deterministic — e.g. the target's image tag has since expired from ECR.
                # Retrying the identical job fails the same way every time, so ack it rather
                # than burn through MAX_RETRIES into the DLQ. The failure is still visible on
                # the Application row (status FAILED, error_message set) and in deploy history.
                logger.exception(f"Rollback for {app_id} failed deterministically; acking without retry")
                DeploymentQueue.ack_job(job)
            except Exception:
                logger.exception(f"Rollback failed for {app_id}")
                DeploymentQueue.nack_job(job)
            finally:
                lock.release(app_id, worker_id)
                _unclaim(app_id)
                _close_db()

        def run_wake(app_id, job):
            lock = DeploymentLock()
            if not lock.acquire(app_id, worker_id):
                logger.warning(f"App {app_id} already locked, leaving in processing queue for retry")
                _unclaim(app_id)
                return
            try:
                execute_wake_job(app_id, job)
            finally:
                lock.release(app_id, worker_id)
                _unclaim(app_id)
                _close_db()

        def run_cleanup(job):
            # H2: deliberately NOT gated on Infrastructure.exited_at, unlike deploy/rollback
            # above. Cleanup only runs after the owner deleted an application (or a retry
            # is discarding partial resources) — refusing it would leave orphaned ECS/ALB
            # resources dangling in the customer's own account after exit, which is the
            # opposite of F6's goal. If LaunchpadDeploymentRole is already gone the AWS
            # call fails and this job nacks into the existing retry/DLQ path, same as any
            # other post-exit AWS failure — no special-casing needed.
            from aws.session import create_boto3_session

            from api.models.infrastructure import Infrastructure
            app_id = job.get('app_id')
            # Tear down AWS resources under the same lock the deploy uses, so a redeploy racing
            # a delete can't have its half-created service/target-group ripped out mid-flight.
            lock = DeploymentLock()
            cleanup_owner = f"cleanup-{worker_id}"
            if not lock.acquire(app_id, cleanup_owner):
                # Same as deploy/rollback: leave it in the processing queue for the reaper to
                # re-queue once the holder releases (or its lock expires). A held lock isn't a
                # failure, so it must not spend a retry — nack_job here burned all three in
                # milliseconds and dead-lettered the cleanup.
                logger.warning(f"App {app_id} locked during cleanup, leaving in processing queue for retry")
                _unclaim(app_id)
                return
            try:
                infra = Infrastructure.objects.get(id=job['infrastructure_id'])
                session = create_boto3_session(infra)
                cleanup = ApplicationCleanupService()
                # No "runtime" key means a job from the legacy ECS shape — route it to ECS so
                # jobs enqueued before this release stay valid.
                if job.get('runtime') == 'eks':
                    from api.k8s.deployer import delete_runtime_resources
                    delete_runtime_resources(session, infra, infra.environments.first(), job.get('refs') or {})
                    logger.info(f"Cleaned up Kubernetes resources for deleted app {app_id}")
                    DeploymentQueue.ack_job(job)
                    return
                if job.get('service_arn'):
                    env = infra.environments.first()
                    cleanup._delete_ecs_service(session, env.cluster_arn if env else None, job['service_arn'])
                if job.get('listener_rule_arn'):
                    cleanup._delete_listener_rule(session, job['listener_rule_arn'])
                if job.get('host_forward_rule_arn'):
                    # F1b part 3a's :443 host-forward rule — a distinct ALB resource from
                    # the :80 path rule above, previously leaked on delete (see
                    # deployment_queue.py:enqueue_cleanup).
                    cleanup._delete_listener_rule(session, job['host_forward_rule_arn'])
                if job.get('target_group_arn'):
                    cleanup._delete_target_group(session, job['target_group_arn'])
                if job.get('task_definition_arn'):
                    cleanup._deregister_task_definition(session, job['task_definition_arn'])
                logger.info(f"Cleaned up AWS resources for deleted app {app_id}")
                DeploymentQueue.ack_job(job)
            except Exception:
                logger.exception(f"AWS cleanup failed for app {app_id}")
                DeploymentQueue.nack_job(job)
            finally:
                lock.release(app_id, cleanup_owner)
                _unclaim(app_id)
                _close_db()

        def drain_infra_queue(infra_id: str, q: queue.Queue):
            """Drain all jobs for one infrastructure serially, then remove the queue."""
            logger.info(f"Infra worker started for {infra_id}")
            while True:
                try:
                    job = q.get(timeout=30)
                except queue.Empty:
                    with infra_queues_lock:
                        if q.empty():
                            del infra_queues[infra_id]
                            logger.info(f"Infra worker exiting for {infra_id}")
                            return
                        # Jobs arrived between the empty check and the lock — keep draining
                    continue

                try:
                    if job.get('action') == 'deploy':
                        run_deploy(job['app_id'], job)
                    elif job.get('action') == 'rollback':
                        run_rollback(job['app_id'], job)
                    elif job.get('action') == 'wake':
                        run_wake(job['app_id'], job)
                except Exception:
                    logger.exception(f"Unhandled error in drain loop for {infra_id}")
                    DeploymentQueue.nack_job(job)
                finally:
                    q.task_done()

        def dispatch(job):
            action = job.get('action', 'deploy')
            if job.get('app_id'):
                _claim(job['app_id'])

            if action == 'cleanup':
                executor.submit(run_cleanup, job)
                return

            infra_id = job.get('infrastructure_id')
            if not infra_id:
                try:
                    app = ApplicationRepository().get_by_id(job['app_id'])
                    infra_id = str(app.infrastructure_id) if app else None
                    _close_db()
                except Exception:
                    infra_id = None

            if not infra_id:
                executor.submit(run_deploy, job['app_id'], job)
                return

            with infra_queues_lock:
                if infra_id not in infra_queues:
                    q = queue.Queue()
                    infra_queues[infra_id] = q
                    q.put(job)
                    executor.submit(drain_infra_queue, infra_id, q)
                    logger.info(f"Spawned new infra worker for {infra_id}")
                else:
                    infra_queues[infra_id].put(job)
                    logger.info(f"Queued job for existing infra worker {infra_id}")

        reap_interval = int(os.environ.get('DEPLOYMENT_REAP_INTERVAL', '120'))

        def _reaper_loop():
            while True:
                time.sleep(reap_interval)
                try:
                    DeploymentQueue.reap_orphaned_processing_jobs(is_claimed=_is_claimed)
                except Exception:
                    logger.exception("Reaper error")

        threading.Thread(target=_reaper_loop, daemon=True, name="deploy-reaper").start()

        while True:
            try:
                job = DeploymentQueue.dequeue_deployment()
                if job:
                    # Claim immediately on dequeue — before the reaper's next scan can observe
                    # the job sitting in the processing queue unowned and re-enqueue a duplicate.
                    if job.get('app_id'):
                        _claim(job['app_id'])
                    dispatch(job)
                else:
                    time.sleep(1)
            except KeyboardInterrupt:
                logger.info("Worker shutting down")
                executor.shutdown(wait=True)
                break
            except Exception:
                logger.exception("Worker error")
                _close_db()
                time.sleep(5)
