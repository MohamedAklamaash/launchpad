from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("api", "0058_drop_resource_ceilings")]

    operations = [
        migrations.AddField(
            model_name="application",
            name="alerts_enabled",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="application",
            name="health_state",
            field=models.CharField(blank=True, default="", max_length=16),
        ),
        migrations.AddField(
            model_name="application",
            name="health_changed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="application",
            name="health_alert_open",
            field=models.BooleanField(default=False),
        ),
    ]
