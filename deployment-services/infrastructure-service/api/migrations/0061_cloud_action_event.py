import django.db.models.deletion
import shared.utils.uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0060_retire_resource_ceilings"),
    ]

    operations = [
        migrations.CreateModel(
            name="CloudActionEvent",
            fields=[
                ("id", models.UUIDField(default=shared.utils.uuid.uuid7_pk, editable=False, primary_key=True, serialize=False)),
                ("infrastructure_id_text", models.CharField(blank=True, default="", max_length=64)),
                ("actor_id", models.CharField(blank=True, default="", max_length=64)),
                ("actor_role", models.CharField(blank=True, default="", max_length=16)),
                ("action", models.CharField(max_length=32)),
                ("kind", models.CharField(max_length=64)),
                ("resource_id", models.TextField()),
                ("resource_name", models.CharField(blank=True, default="", max_length=256)),
                ("region", models.CharField(blank=True, default="", max_length=32)),
                ("detail", models.JSONField(blank=True, default=dict)),
                ("outcome", models.CharField(max_length=16)),
                ("code", models.CharField(blank=True, default="", max_length=48)),
                ("message", models.TextField(blank=True, default="")),
                ("simulated", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("infrastructure", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="cloud_action_events", to="api.infrastructure")),
            ],
            options={
                "indexes": [models.Index(fields=["infrastructure", "created_at"], name="cae_infra_created_idx")],
            },
        ),
    ]
