import re

from django.db import migrations
from django.db.models import Q


def _app_slug(name: str) -> str:
    return re.sub(r'[^a-z0-9._-]', '-', (name or '').lower()).strip('-')


def backfill_legacy_log_group_name(apps, schema_editor):
    Application = apps.get_model('api', 'Application')
    Deployment = apps.get_model('api', 'Deployment')

    deployed_app_ids = set(Deployment.objects.values_list('application_id', flat=True))

    candidates = Application.objects.filter(log_group_name__isnull=True).filter(
        (Q(deployment_url__isnull=False) & ~Q(deployment_url=''))
        | (Q(task_definition_arn__isnull=False) & ~Q(task_definition_arn=''))
        | (Q(service_arn__isnull=False) & ~Q(service_arn=''))
        | Q(id__in=deployed_app_ids)
    )
    for app in candidates.only('id', 'name'):
        app.log_group_name = f"/ecs/{_app_slug(app.name)}-task"
        app.save(update_fields=['log_group_name'])


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0034_application_log_group_name'),
    ]

    operations = [
        migrations.RunPython(backfill_legacy_log_group_name, migrations.RunPython.noop),
    ]
