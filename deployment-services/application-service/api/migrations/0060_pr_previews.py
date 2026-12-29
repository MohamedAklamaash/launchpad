import django.db.models.deletion
import shared.utils.uuid
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("api", "0059_application_health_alerts")]

    operations = [
        migrations.AddField(
            "application", "preview_deployments", models.BooleanField(default=False),
        ),
        migrations.AddField(
            "application", "preview_max_concurrent", models.PositiveSmallIntegerField(default=3),
        ),
        migrations.AddField(
            "application", "preview_database_ids", models.JSONField(blank=True, default=list),
        ),
        migrations.CreateModel(
            name="PullRequestPreview",
            fields=[
                ("id", models.UUIDField(default=shared.utils.uuid.uuid7_pk, editable=False, primary_key=True, serialize=False)),
                ("pr_number", models.PositiveIntegerField()),
                ("pr_title", models.CharField(blank=True, default="", max_length=255)),
                ("pr_url", models.CharField(blank=True, default="", max_length=512)),
                ("head_sha", models.CharField(max_length=40)),
                ("expires_at", models.DateTimeField()),
                ("comment_id", models.BigIntegerField(blank=True, null=True)),
                ("dropped_env_keys", models.JSONField(blank=True, default=list)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("application", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="pr_preview", to="api.application")),
                ("parent", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="pr_previews", to="api.application")),
            ],
            options={"db_table": "pr_previews"},
        ),
        migrations.AddConstraint(
            "pullrequestpreview",
            models.UniqueConstraint(fields=("parent", "pr_number"), name="pr_preview_one_per_pr"),
        ),
        migrations.AddIndex(
            "pullrequestpreview", models.Index(fields=["expires_at"], name="pr_previews_expires_idx"),
        ),
    ]
