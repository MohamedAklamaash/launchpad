from django.db import migrations, models
from shared.utils.org_id import personal_org_id


def backfill_organization_id(apps, schema_editor):
    """Last stamp before NOT NULL. Same rules as 0039/0041: an Infrastructure gets its
    owner's personal org, a Database its Infrastructure's. Stamped rows are untouched."""
    Infrastructure = apps.get_model('api', 'Infrastructure')
    Database = apps.get_model('api', 'Database')

    owner_ids = Infrastructure.objects.filter(
        organization_id__isnull=True,
    ).values_list('user_id', flat=True).distinct()
    for owner_id in owner_ids:
        Infrastructure.objects.filter(
            user_id=owner_id, organization_id__isnull=True,
        ).update(organization_id=personal_org_id(owner_id))

    org_ids = Database.objects.filter(
        organization_id__isnull=True,
    ).values_list('environment__infrastructure__organization_id', flat=True).distinct()
    for org_id in org_ids:
        Database.objects.filter(
            environment__infrastructure__organization_id=org_id, organization_id__isnull=True,
        ).update(organization_id=org_id)


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0044_policyrefreshevent_refused_infrastructure"),
    ]

    operations = [
        migrations.RunPython(backfill_organization_id, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="infrastructure",
            name="organization_id",
            field=models.UUIDField(editable=False),
        ),
        migrations.AlterField(
            model_name="database",
            name="organization_id",
            field=models.UUIDField(editable=False),
        ),
    ]
