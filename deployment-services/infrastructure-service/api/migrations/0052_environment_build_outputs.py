from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0051_infrastructure_provider_consent"),
    ]

    operations = [
        migrations.AddField(
            model_name="environment",
            name="build_project",
            field=models.CharField(blank=True, max_length=255, null=True),
        ),
        migrations.AddField(
            model_name="environment",
            name="build_source_bucket",
            field=models.CharField(blank=True, max_length=255, null=True),
        ),
        migrations.AddField(
            model_name="environment",
            name="build_log_group",
            field=models.CharField(blank=True, max_length=512, null=True),
        ),
    ]
