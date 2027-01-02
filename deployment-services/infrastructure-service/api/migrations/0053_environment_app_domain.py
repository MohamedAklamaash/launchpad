from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0052_environment_build_outputs"),
    ]

    operations = [
        migrations.AddField(
            model_name="environment",
            name="app_domain",
            field=models.CharField(blank=True, max_length=255, null=True),
        ),
        migrations.AddField(
            model_name="environment",
            name="cdn_distribution_id",
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
        migrations.AddField(
            model_name="environment",
            name="origin_verify_secret",
            field=models.CharField(blank=True, max_length=128, null=True),
        ),
    ]
