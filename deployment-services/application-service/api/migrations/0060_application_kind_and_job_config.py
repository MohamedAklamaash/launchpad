from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("api", "0059_application_health_alerts")]

    operations = [
        migrations.AddField(
            model_name="application",
            name="kind",
            field=models.CharField(default="web", max_length=16),
        ),
        migrations.AddField(
            model_name="application",
            name="job_config",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="application",
            name="job_state",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
