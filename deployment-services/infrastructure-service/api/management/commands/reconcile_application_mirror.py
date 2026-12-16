from api.services import application_mirror
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = (
        "Make infrastructure-service's Application mirror match application-service now "
        "(the worker also does this every INFRA_APPLICATION_MIRROR_RECONCILE_INTERVAL_SECONDS)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--infrastructure", help="only this infrastructure id")

    def handle(self, *args, **options):
        try:
            result = application_mirror.reconcile(options.get("infrastructure"))
        except application_mirror.ApplicationMirrorUnavailable as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            f"application-service holds {result.upstream} application(s); "
            f"mirror: added {result.added}, removed {result.removed}"
        )
