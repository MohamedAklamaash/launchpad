from api.models.infrastructure import Infrastructure
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Republish infrastructure.exited for every already-exited Infrastructure"

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Report what would be republished without publishing")

    def handle(self, *args, dry_run, **options):
        from api.messaging.producer.producer import infra_producer

        infras = Infrastructure.objects.filter(exited_at__isnull=False).order_by("id")
        count = 0
        if not dry_run:
            infra_producer.connect()
        for infra in infras.iterator():
            count += 1
            if dry_run:
                self.stdout.write(f"[dry-run] would republish {infra.id} (exited {infra.exited_at})")
                continue
            infra_producer.publish_infrastructure_exited(infra.id, infra.exited_at)
            self.stdout.write(f"republished {infra.id}")

        verb = "would republish" if dry_run else "republished"
        self.stdout.write(self.style.SUCCESS(f"republish_exited_events: {verb} {count} infrastructure(s)"))
