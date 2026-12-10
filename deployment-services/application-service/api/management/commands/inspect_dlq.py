import json
import logging

from django.core.management.base import BaseCommand

from api.services.deployment_queue import DeploymentQueue

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Inspect and optionally replay jobs from the deployment DLQ, or (--org-events) the org.events DLQ'

    def add_arguments(self, parser):
        parser.add_argument('--replay', action='store_true', help='Move all DLQ jobs back to the main queue')
        parser.add_argument('--org-events', action='store_true',
                            help='Act on the org.events dead-letter queue instead of the deployment DLQ')
        parser.add_argument('--purge', action='store_true', help='With --org-events: drop every dead letter')
        parser.add_argument('--limit', type=int, default=50, help='With --org-events: messages to list or replay')

    def handle(self, *args, **options):
        if options['org_events']:
            from shared.messaging.dead_letters import run_dead_letter_command

            from api.common.envs.application import app_config
            from api.messaging.consumers.org_events import OrgEventConsumer

            run_dead_letter_command(
                app_config.rabbitmq_url, OrgEventConsumer.QUEUE_NAME, write=self.stdout.write,
                do_replay=options['replay'], do_purge=options['purge'], limit=options['limit'],
            )
            return
        r = DeploymentQueue.get_redis()
        dlq = DeploymentQueue.DLQ_NAME
        depth = r.llen(dlq)
        self.stdout.write(f"DLQ depth: {depth}")

        if depth == 0:
            return

        jobs = r.lrange(dlq, 0, -1)
        for i, raw in enumerate(jobs):
            try:
                job = json.loads(raw)
                self.stdout.write(f"  [{i}] app_id={job.get('app_id')} action={job.get('action')} retries={job.get('retry_count')}")
            except Exception:
                self.stdout.write(f"  [{i}] <unparseable: {raw[:80]}>")

        if options['replay']:
            replayed = 0
            while True:
                raw = r.lpop(dlq)
                if not raw:
                    break
                try:
                    job = json.loads(raw)
                    job['retry_count'] = 0
                    r.rpush(DeploymentQueue.QUEUE_NAME, json.dumps(job))
                    replayed += 1
                except Exception as e:
                    r.rpush(dlq, raw)
                    self.stderr.write(f"Failed to replay job, returned to DLQ: {e}")
                    break
            self.stdout.write(f"Replayed {replayed} job(s) from DLQ to main queue")
