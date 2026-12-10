from api.common.envs.application import app_config
from api.messaging.consumer.org_consumer import OrgEventConsumer
from django.core.management.base import BaseCommand
from shared.messaging.dead_letters import run_dead_letter_command


class Command(BaseCommand):
    help = "Inspect the org.events dead-letter queue; --replay sends messages back, --purge drops them"

    def add_arguments(self, parser):
        parser.add_argument("--org-events", action="store_true", help="Accepted for parity with application-service")
        parser.add_argument("--replay", action="store_true", help="Republish dead letters to their original exchange")
        parser.add_argument("--purge", action="store_true", help="Drop every dead letter")
        parser.add_argument("--limit", type=int, default=50, help="Messages to list or replay")

    def handle(self, *args, **options):
        run_dead_letter_command(
            app_config.rabbitmq_url, OrgEventConsumer.QUEUE_NAME, write=self.stdout.write,
            do_replay=options["replay"], do_purge=options["purge"], limit=options["limit"],
        )
