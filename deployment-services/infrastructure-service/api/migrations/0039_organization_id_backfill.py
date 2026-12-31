from django.db import migrations, models
from shared.utils.org_id import personal_org_id


def backfill_organization_id(apps, schema_editor):
    Infrastructure = apps.get_model('api', 'Infrastructure')
    Database = apps.get_model('api', 'Database')

    owner_ids = Infrastructure.objects.filter(
        organization_id__isnull=True,
    ).values_list('user_id', flat=True).distinct()
    for owner_id in owner_ids:
        Infrastructure.objects.filter(
            user_id=owner_id, organization_id__isnull=True,
        ).update(organization_id=personal_org_id(owner_id))

    owner_ids = Database.objects.filter(
        organization_id__isnull=True,
    ).values_list('environment__infrastructure__user_id', flat=True).distinct()
    for owner_id in owner_ids:
        Database.objects.filter(
            environment__infrastructure__user_id=owner_id, organization_id__isnull=True,
        ).update(organization_id=personal_org_id(owner_id))


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0038_f8_onboarding_method_cfn_stack_name"),
    ]

    operations = [
        migrations.AddField(
            model_name="database",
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
