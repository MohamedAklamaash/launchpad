from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0053_environment_app_domain"),
    ]

    operations = [
        migrations.AddField(
            model_name="customdomainroute",
            name="distribution_domain",
            field=models.CharField(blank=True, max_length=255, null=True),
        ),
        migrations.AddField(
            model_name="customdomainroute",
            name="distribution_id",
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
        migrations.AddField(
            model_name="customdomainroute",
            name="routing_mode",
            field=models.CharField(default="alb", max_length=8),
        ),
    ]
