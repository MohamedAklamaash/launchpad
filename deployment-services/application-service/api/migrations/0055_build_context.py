import django.db.models.deletion
import shared.utils.uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0054_custom_domain_route_cdn"),
    ]

    operations = [
        migrations.CreateModel(
            name="BuildContext",
            fields=[
                ("id", models.UUIDField(default=shared.utils.uuid.uuid7_pk, editable=False, primary_key=True, serialize=False)),
                ("build_id", models.CharField(db_index=True, max_length=64)),
                ("token_hash", models.CharField(max_length=128, unique=True)),
                ("content", models.BinaryField()),
                ("size_bytes", models.IntegerField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("expires_at", models.DateTimeField(db_index=True)),
                ("fetched_at", models.DateTimeField(blank=True, null=True)),
                ("application", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, related_name="build_contexts", to="api.application",
                )),
            ],
        ),
    ]
