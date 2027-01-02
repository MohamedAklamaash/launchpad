from django.db import migrations
from shared.utils.org_id import personal_org_id


def backfill_organization_id(apps, schema_editor):
    Infrastructure = apps.get_model('api', 'Infrastructure')
    Billing = apps.get_model('api', 'Billing')

    owner_ids = Infrastructure.objects.filter(
        organization_id__isnull=True, user_id__isnull=False,
    ).values_list('user_id', flat=True).distinct()
    for owner_id in owner_ids:
        Infrastructure.objects.filter(
            user_id=owner_id, organization_id__isnull=True,
        ).update(organization_id=personal_org_id(owner_id))

    for billing in Billing.objects.filter(organization_id__isnull=True):
        infra_id = (billing.metadata or {}).get('infrastructure_id')
        infra = Infrastructure.objects.filter(id=infra_id).first() if infra_id else None
        if infra is not None and infra.organization_id is not None:
            org_id = infra.organization_id
        else:
            org_id = personal_org_id(billing.user_id)
        Billing.objects.filter(pk=billing.pk, organization_id__isnull=True).update(organization_id=org_id)


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0007_org_events_read_model"),
    ]

    operations = [
        migrations.RunPython(backfill_organization_id, migrations.RunPython.noop),
    ]
