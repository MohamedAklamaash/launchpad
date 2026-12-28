import logging
import os

import redis

from api.services.deployment_queue import _pool

logger = logging.getLogger(__name__)

_RELEASE_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
else
    return 0
end
"""
_RENEW_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('expire', KEYS[1], ARGV[2])
else
    return 0
end
"""


# The lock's TTL is the time an application stays blocked after the worker holding it dies (the
# reaper re-queues the job once the key is gone). It only has to outlive a few missed heartbeats,
# not a whole deployment: the heartbeat renews it for as long as the job runs.
DEFAULT_LOCK_TIMEOUT_SECONDS = 90
MIN_HEARTBEATS_PER_TTL = 3


def lock_timeout_seconds() -> int:
    return max(15, int(os.environ.get('DEPLOYMENT_LOCK_TIMEOUT', str(DEFAULT_LOCK_TIMEOUT_SECONDS))))


def heartbeat_seconds(timeout: int) -> int:
    """Renew often enough that two missed heartbeats still leave the lock standing."""
    configured = os.environ.get('DEPLOYMENT_LOCK_HEARTBEAT_SECONDS')
    interval = int(configured) if configured else timeout // MIN_HEARTBEATS_PER_TTL
    return max(1, min(interval, timeout // MIN_HEARTBEATS_PER_TTL))


class DeploymentLock:
    def __init__(self):
        self.redis_client = redis.Redis(connection_pool=_pool)
        self.lock_timeout = lock_timeout_seconds()
        self.heartbeat_interval = heartbeat_seconds(self.lock_timeout)
        self._heartbeat_threads: dict = {}
        self._release_script = self.redis_client.register_script(_RELEASE_LUA)
        self._renew_script = self.redis_client.register_script(_RENEW_LUA)

    def acquire(self, app_id, worker_id):
        lock_key = f"deployment:lock:{app_id}"
        acquired = self.redis_client.set(lock_key, worker_id, nx=True, ex=self.lock_timeout)
        if acquired:
            logger.info(f"Worker {worker_id} acquired lock for app {app_id}")
            self._start_heartbeat(app_id, worker_id)
            return True
        current_owner = self.redis_client.get(lock_key)
        logger.warning(f"App {app_id} is locked by {current_owner}")
        return False

    def release(self, app_id, worker_id):
        self._stop_heartbeat(app_id)
        lock_key = f"deployment:lock:{app_id}"
        released = self._release_script(keys=[lock_key], args=[worker_id])
        if released:
            logger.info(f"Worker {worker_id} released lock for app {app_id}")
            return True
        logger.warning(f"Worker {worker_id} cannot release lock for app {app_id} (not owner / already expired)")
        return False

    def is_locked(self, app_id):
        return self.redis_client.exists(f"deployment:lock:{app_id}") > 0

    def _start_heartbeat(self, app_id, worker_id):
        import threading
        stop_event = threading.Event()
        self._heartbeat_threads[app_id] = stop_event
        t = threading.Thread(target=self._heartbeat_loop, args=(app_id, worker_id, stop_event),
                             daemon=True, name=f"heartbeat-{app_id}")
        t.start()

    def _heartbeat_loop(self, app_id, worker_id, stop_event, interval=None):
        """Renews the lock for as long as the job runs. A transient Redis error must not end the loop:
        with a short TTL a silently dead heartbeat hands the application to a second worker mid-deploy.
        Only a lost lock (the key is gone or owned by someone else) stops it, loudly."""
        lock_key = f"deployment:lock:{app_id}"
        while not stop_event.wait(self.heartbeat_interval if interval is None else interval):
            try:
                renewed = self._renew_script(keys=[lock_key], args=[worker_id, self.lock_timeout])
            except Exception as e:
                logger.warning(f"Heartbeat for app {app_id} could not renew the lock (retrying): {e}")
                continue
            if not renewed:
                logger.error(f"Worker {worker_id} lost the lock for app {app_id}; another worker may now take it")
                break

    def _stop_heartbeat(self, app_id):
        event = self._heartbeat_threads.pop(app_id, None)
        if event:
            event.set()
