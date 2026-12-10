import logging
import os
import threading

from django.db import connections

logger = logging.getLogger("api.management.commands.run_worker")

LOCK_HEARTBEAT_SECONDS = int(os.environ.get('INFRA_LOCK_HEARTBEAT_SECONDS', '60'))


class LockHeartbeat:
    def __init__(self, infra_id, lock_token, interval=LOCK_HEARTBEAT_SECONDS):
        self._infra_id = infra_id
        self._lock_token = lock_token
        self._interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def _run(self):
        from api.services.infra_queue import InfraQueue
        try:
            while not self._stop.wait(self._interval):
                try:
                    if not InfraQueue.refresh_db_lock(self._infra_id, self._lock_token):
                        logger.warning(f"Heartbeat: lock for {self._infra_id} no longer owned")
                except Exception:
                    logger.warning(f"Heartbeat refresh failed for {self._infra_id}; retrying", exc_info=True)
                    _close_db()
        finally:
            _close_db()

    def stop(self):
        self._stop.set()


def _close_db():
    for conn in connections.all():
        conn.close_if_unusable_or_obsolete()
