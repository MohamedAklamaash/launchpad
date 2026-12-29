import logging
import os
import queue
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from aws.github_source import SourceFetchError
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connections
from shared import kill_switch
from shared.observability.request_context import run_in_job_context

from api.builds.port import BuildError
from api.runtimes.registry import PreviewRuntimeUnavailable
from api.services.application_deployment_service import BuildLimitExceeded
from api.services.pr_preview_comment import post_preview_comment
from api.services.pr_preview_leftovers import delete_preview_leftovers
from api.services.pr_preview_service import prepare_for_deploy, reap_due_previews

os.environ['DB_CONN_MAX_AGE'] = '0'

logger = logging.getLogger(__name__)

MAX_INFRA_WORKERS = int(os.environ.get('DEPLOYMENT_MAX_INFRA_WORKERS', '10'))
KILL_SWITCH_PARK_SECONDS = 60


def _close_db():
    for conn in connections.all():
        conn.close()


def execute_deploy_job(app_id, job):
    from api.repositories.application import ApplicationRepository
    from api.services.application_deployment_service import ApplicationDeploymentService
    from api.services.deployment_queue import DeploymentQueue

    app = ApplicationRepository().get_by_id(app_id)
    if not app:
        logger.error(f"Application {app_id} not found")
        DeploymentQueue.ack_job(job)
        return

    if app.infrastructure.exited_at is not None:
        logger.info(f"Skipping deploy for {app_id}: infrastructure has exited")
        DeploymentQueue.ack_job(job)
        return

    if job.get('source') == 'webhook' and app.auto_deploy_paused:
        logger.info(f"Skipping webhook-triggered deploy for {app_id}: auto-deploy is paused")
        DeploymentQueue.ack_job(job)
        return

    if not prepare_for_deploy(app):
        logger.info(f"Skipping deploy for {app_id}: its preview deployments are switched off")
        DeploymentQueue.ack_job(job)
        return

    url = ApplicationDeploymentService().deploy_application(app)
    logger.info(f"Deployed {app_id} at {url}")
    if getattr(app, 'pr_preview', None) is not None:
        post_preview_comment(app)
    DeploymentQueue.ack_job(job)


def settle_deploy_job(app_id, job):
    from api.services.deployment_queue import DeploymentQueue

    try:
        execute_deploy_job(app_id, job)
    except BuildLimitExceeded as e:
        logger.warning(f"Deploy for {app_id} refused by a build limit: {e}")
        DeploymentQueue.ack_job(job)
    except (BuildError, SourceFetchError) as e:
        logger.warning(f"Deploy for {app_id} failed without retry: {e}")
        DeploymentQueue.ack_job(job)
    except PreviewRuntimeUnavailable as e:
        logger.warning(f"Deploy for {app_id} refused: {e}")
        DeploymentQueue.ack_job(job)
    except Exception:
        logger.exception(f"Deployment failed for {app_id}")
        DeploymentQueue.nack_job(job)


def execute_rollback_job(app_id, job):
    from api.models.deployment import Deployment
    from api.repositories.application import ApplicationRepository
    from api.services.application_deployment_service import ApplicationDeploymentService
    from api.services.deployment_queue import DeploymentQueue

    app = ApplicationRepository().get_by_id(app_id)
    if not app:
        logger.error(f"Application {app_id} not found")
        DeploymentQueue.ack_job(job)
        return

    if app.infrastructure.exited_at is not None:
        logger.info(f"Skipping rollback for {app_id}: infrastructure has exited")
        DeploymentQueue.ack_job(job)
        return

    try:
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


CLEANUP_REF_KEYS = ('service_arn', 'listener_rule_arn', 'host_forward_rule_arn', 'target_group_arn', 'task_definition_arn')


def live_refs(app_id) -> set:
    """The AWS resources the application row points at right now: whatever a newer deployment has
    registered since a cleanup job was queued is live again and must not be deleted by that job."""
    from api.models.application import Application

    row = Application.objects.filter(id=app_id).values(*CLEANUP_REF_KEYS).first()
    return {value for value in (row or {}).values() if value}


def without_live_refs(job: dict, live: set) -> dict:
    return {key: (None if key in CLEANUP_REF_KEYS and value in live else value) for key, value in job.items()}


def cleanup_session(infrastructure):
    """Launchpad's AWS session for the resources a cleanup job deletes, or None for a cluster
    Launchpad reaches without one (a bring-your-own cluster, a brokered GKE/AKS target): asking AWS
    for a session there raised PlatformAwsNotConfigured and left the customer's namespace full."""
    from api.k8s.targets import platform_session

    return platform_session(infrastructure)


class Command(BaseCommand):
    help = 'Run the deployment worker'

    def handle(self, *args, **options):
        from api.repositories.application import ApplicationRepository
        from api.services.application_cleanup_service import ApplicationCleanupService
        from api.services.deployment_lock import DeploymentLock
        from api.services.deployment_queue import DeploymentQueue

        worker_id = str(uuid.uuid4())[:8]
        logger.info(f"Starting deployment worker {worker_id} (max {MAX_INFRA_WORKERS} parallel infrastructures)")

        try:
            recovered = DeploymentQueue.recover_processing_jobs()
            logger.info(f"Startup: recovered {recovered} in-flight job(s) from processing queue")
        except Exception as e:
            logger.critical(f"CRITICAL: Failed to recover processing jobs on startup: {e}")
            raise

        infra_queues: dict[str, queue.Queue] = {}
        infra_queues_lock = threading.Lock()
        executor = ThreadPoolExecutor(max_workers=MAX_INFRA_WORKERS, thread_name_prefix='infra-worker')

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

            from api.models.infrastructure import Infrastructure
            app_id = job.get('app_id')
            lock = DeploymentLock()
            cleanup_owner = f"cleanup-{worker_id}"
            if not lock.acquire(app_id, cleanup_owner):
                logger.warning(f"App {app_id} locked during cleanup, leaving in processing queue for retry")
                _unclaim(app_id)
                return
            try:
                infra = Infrastructure.objects.get(id=job['infrastructure_id'])
                session = cleanup_session(infra)

                def remove_preview_leftovers():
                    if job.get('preview_leftovers') and session is not None:
                        delete_preview_leftovers(session, infra.environments.first(), job['preview_leftovers'])

                cleanup = ApplicationCleanupService()
                from api.runtimes.registry import runtime_by_ref
                owner_runtime = runtime_by_ref(job.get('runtime'))
                if owner_runtime is not None:
                    owner_runtime.cleanup(session, job.get('refs') or {})
                    logger.info(f"Cleaned up {owner_runtime.label} resources for deleted app {app_id}")
                    remove_preview_leftovers()
                    DeploymentQueue.ack_job(job)
                    return
                from api.k8s.deployer import K8S_RUNTIME_REFS
                if job.get('runtime') in K8S_RUNTIME_REFS:
                    from api.k8s.deployer import delete_runtime_resources
                    delete_runtime_resources(session, infra, infra.environments.first(), job.get('refs') or {})
                    logger.info(f"Cleaned up Kubernetes resources for deleted app {app_id}")
                    remove_preview_leftovers()
                    DeploymentQueue.ack_job(job)
                    return
                # A cleanup job carries the ARNs as they were when it was queued. If a newer deployment
                # has since registered the same resource on the application row, that resource is live
                # again and belongs to it: skip it instead of deleting a running service.
                job = without_live_refs(job, live_refs(app_id))
                if job.get('job_refs'):
                    from api.jobs.cleanup import cleanup_job_resources
                    cleanup_job_resources(session, job['job_refs'])
                if job.get('service_arn'):
                    env = infra.environments.first()
                    cleanup._delete_ecs_service(session, env.cluster_arn if env else None, job['service_arn'])
                if job.get('listener_rule_arn'):
                    cleanup._delete_listener_rule(session, job['listener_rule_arn'])
                if job.get('host_forward_rule_arn'):
                    cleanup._delete_listener_rule(session, job['host_forward_rule_arn'])
                if job.get('target_group_arn'):
                    cleanup._delete_target_group(session, job['target_group_arn'])
                if job.get('task_definition_arn'):
                    cleanup._deregister_task_definition(session, job['task_definition_arn'])
                logger.info(f"Cleaned up AWS resources for deleted app {app_id}")
                remove_preview_leftovers()
                DeploymentQueue.ack_job(job)
            except Exception:
                logger.exception(f"AWS cleanup failed for app {app_id}")
                DeploymentQueue.nack_job(job)
            finally:
                lock.release(app_id, cleanup_owner)
                _unclaim(app_id)
                _close_db()

        def drain_infra_queue(infra_id: str, q: queue.Queue):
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
                    continue

                try:
                    action = {'deploy': run_deploy, 'rollback': run_rollback, 'wake': run_wake}.get(job.get('action'))
                    if action:
                        run_in_job_context(job, action, job['app_id'], job)
                except Exception:
                    logger.exception(f"Unhandled error in drain loop for {infra_id}")
                    DeploymentQueue.nack_job(job)
                finally:
                    q.task_done()

        def dispatch(job):
            action = job.get('action', 'deploy')
            if action != 'cleanup' and kill_switch.is_paused():
                logger.warning(f"Kill switch on: parking {action} for {job.get('app_id')} for {KILL_SWITCH_PARK_SECONDS}s")
                DeploymentQueue.park_job(job, KILL_SWITCH_PARK_SECONDS)
                return
            if job.get('app_id'):
                _claim(job['app_id'])

            if action == 'cleanup':
                executor.submit(run_in_job_context, job, run_cleanup, job)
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
                executor.submit(run_in_job_context, job, run_deploy, job['app_id'], job)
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

        # A job whose lock was held by a dead worker waits in the processing queue until the reaper
        # sees the lock gone (the lock expires within DEPLOYMENT_LOCK_TIMEOUT), so this interval is
        # the other half of how long a dead worker blocks an application. One LRANGE plus one
        # EXISTS per job: cheap enough to run often.
        reap_interval = int(os.environ.get('DEPLOYMENT_REAP_INTERVAL', '30'))

        def _reaper_loop():
            while True:
                time.sleep(reap_interval)
                try:
                    DeploymentQueue.reap_orphaned_processing_jobs(is_claimed=_is_claimed)
                except Exception:
                    logger.exception("Reaper error")

        threading.Thread(target=_reaper_loop, daemon=True, name="deploy-reaper").start()

        from api.services.app_health_monitor import start_health_monitor
        start_health_monitor()

        def _preview_reaper_loop():
            interval = settings.PREVIEW_REAP_INTERVAL_SECONDS
            while True:
                time.sleep(interval)
                try:
                    outcome = reap_due_previews()
                    if any(outcome.values()):
                        logger.info(f"Preview reaper: {outcome}")
                except Exception:
                    logger.exception("Preview reaper error")
                finally:
                    _close_db()

        threading.Thread(target=_preview_reaper_loop, daemon=True, name="preview-reaper").start()

        while True:
            try:
                job = DeploymentQueue.dequeue_deployment()
                if job:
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
