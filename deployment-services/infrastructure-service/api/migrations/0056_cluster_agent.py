import django.db.models.deletion
import shared.utils.uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0055_nuke_run_teardown_state"),
    ]

    operations = [
        migrations.CreateModel(
            name="ClusterAgent",
            fields=[
                ("infrastructure", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE, primary_key=True, related_name="cluster_agent",
                    serialize=False, to="api.infrastructure",
                )),
                ("last_seen_at", models.DateTimeField(blank=True, null=True)),
                ("agent_version", models.CharField(blank=True, default="", max_length=32)),
                ("namespace", models.CharField(blank=True, default="", max_length=63)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
        ),
        migrations.CreateModel(
            name="ClusterAgentCommand",
            fields=[
                ("id", models.UUIDField(default=shared.utils.uuid.uuid7_pk, editable=False, primary_key=True, serialize=False)),
                ("status", models.CharField(
                    choices=[("PENDING", "PENDING"), ("RUNNING", "RUNNING"), ("DONE", "DONE"), ("EXPIRED", "EXPIRED")],
                    db_index=True, default="PENDING", max_length=16,
                )),
                ("signed", models.JSONField()),
                ("result_status", models.IntegerField(blank=True, null=True)),
                ("result_body", models.JSONField(blank=True, null=True)),
                ("error", models.TextField(blank=True, default="")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("expires_at", models.DateTimeField(db_index=True)),
                ("picked_at", models.DateTimeField(blank=True, null=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("infrastructure", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, related_name="agent_commands", to="api.infrastructure",
                )),
            ],
            options={
                "indexes": [models.Index(fields=["infrastructure", "status", "created_at"], name="api_cluster_infrast_9f1a70_idx")],
            },
        ),
    ]
