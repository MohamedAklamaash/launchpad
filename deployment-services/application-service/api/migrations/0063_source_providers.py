import django.db.models.deletion
import shared.utils.uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("api", "0062_application_kind_and_job_config")]

    operations = [
        migrations.AddField(
            model_name="application",
            name="source_provider",
            field=models.CharField(default="github", max_length=16),
        ),
        migrations.CreateModel(
            name="SourceCredential",
            fields=[
                ("id", models.UUIDField(default=shared.utils.uuid.uuid7_pk, editable=False, primary_key=True, serialize=False)),
                ("provider", models.CharField(max_length=16)),
                ("base_url", models.CharField(max_length=255)),
                ("account_label", models.CharField(blank=True, default="", max_length=255)),
                ("sealed_token", models.TextField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="source_credentials", to=settings.AUTH_USER_MODEL)),
            ],
            options={"db_table": "source_credentials"},
        ),
        migrations.AddConstraint(
            model_name="sourcecredential",
            constraint=models.UniqueConstraint(fields=("user", "provider", "base_url"), name="source_credential_one_per_host"),
        ),
    ]
