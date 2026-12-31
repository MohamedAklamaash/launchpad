from django.db import migrations, models
from shared.utils.org_id import personal_org_id


def backfill_organization_id(apps, schema_editor):
    Infrastructure = apps.get_model('api', 'Infrastructure')
    Application = apps.get_model('api', 'Application')

    owner_ids = Infrastructure.objects.filter(
        organization_id__isnull=True,
    ).values_list('user_id', flat=True).distinct()
    for owner_id in owner_ids:
        Infrastructure.objects.filter(
            user_id=owner_id, organization_id__isnull=True,
        ).update(organization_id=personal_org_id(owner_id))

    owner_ids = Application.objects.filter(
        organization_id__isnull=True,
    ).values_list('infrastructure__user_id', flat=True).distinct()
    for owner_id in owner_ids:
        Application.objects.filter(
            infrastructure__user_id=owner_id, organization_id__isnull=True,
        ).update(organization_id=personal_org_id(owner_id))


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0042_build_log_access"),
    ]

    operations = [
        migrations.AddField(
            model_name="application",
            name="organization_id",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="infrastructure",
            name="organization_id",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.RunPython(backfill_organization_id, migrations.RunPython.noop),
    ]
