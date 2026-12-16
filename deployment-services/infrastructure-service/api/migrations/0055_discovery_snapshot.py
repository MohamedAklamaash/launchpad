import django.db.models.deletion
import shared.utils.uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0054_custom_domain_cdn_dns"),
    ]

    operations = [
        migrations.CreateModel(
            name="DiscoverySnapshot",
            fields=[
                ("id", models.UUIDField(default=shared.utils.uuid.uuid7_pk, editable=False, primary_key=True, serialize=False)),
                ("regions_key", models.CharField(max_length=512)),
                ("payload", models.JSONField()),
                ("fetched_at", models.DateTimeField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("infrastructure", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="discovery_snapshots", to="api.infrastructure")),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("infrastructure", "regions_key"), name="unique_discovery_snapshot_regions"),
                ],
            },
        ),
    ]
