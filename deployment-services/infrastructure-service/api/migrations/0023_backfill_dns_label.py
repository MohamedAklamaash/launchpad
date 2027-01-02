import secrets

from django.db import migrations

MAX_ATTEMPTS = 5


def backfill(apps, schema_editor):
    Infrastructure = apps.get_model('api', 'Infrastructure')
    ReservedDnsLabel = apps.get_model('api', 'ReservedDnsLabel')

    taken = set(ReservedDnsLabel.objects.values_list('label', flat=True))
    for infra in Infrastructure.objects.filter(dns_label__isnull=True).iterator():
        for _ in range(MAX_ATTEMPTS):
            candidate = secrets.token_hex(8)
            if candidate in taken:
                continue
            taken.add(candidate)
            ReservedDnsLabel.objects.create(label=candidate, infrastructure_id=infra.id)
            infra.dns_label = candidate
            infra.save(update_fields=['dns_label'])
            break
        else:
            raise RuntimeError(
                f"Could not mint a unique dns_label for infrastructure {infra.id} "
                f"after {MAX_ATTEMPTS} attempts — check the RNG."
            )


def unbackfill(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0022_custom_domain'),
    ]

    operations = [
        migrations.RunPython(backfill, unbackfill),
    ]
