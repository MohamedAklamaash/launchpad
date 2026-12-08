from django.db import migrations, models
from shared.utils.org_id import personal_org_id


def backfill_organization_id(apps, schema_editor):
    """Last stamp before NOT NULL. An Infrastructure mirror gets its owner's personal org,
    an Application its Infrastructure's. Stamped rows are untouched."""
    Infrastructure = apps.get_model('api', 'Infrastructure')
    Application = apps.get_model('api', 'Application')

    owner_ids = Infrastructure.objects.filter(
        organization_id__isnull=True,
    ).values_list('user_id', flat=True).distinct()
    for owner_id in owner_ids:
        Infrastructure.objects.filter(
            user_id=owner_id, organization_id__isnull=True,
        ).update(organization_id=personal_org_id(owner_id))

    org_ids = Application.objects.filter(
        organization_id__isnull=True,
    ).values_list('infrastructure__organization_id', flat=True).distinct()
    for org_id in org_ids:
        Application.objects.filter(
            infrastructure__organization_id=org_id, organization_id__isnull=True,
        ).update(organization_id=org_id)


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0045_organization_id_rebackfill"),
    ]

    operations = [
        migrations.RunPython(backfill_organization_id, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="infrastructure",
            name="organization_id",
            field=models.UUIDField(editable=False),
        ),
        migrations.AlterField(
            model_name="application",
            name="organization_id",
            field=models.UUIDField(editable=False),
        ),
    ]
