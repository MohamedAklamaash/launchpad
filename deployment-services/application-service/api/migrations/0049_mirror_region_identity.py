from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0048_multicloud_provider_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="infrastructure",
            name="provider_identity",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="infrastructure",
            name="region",
            field=models.CharField(blank=True, max_length=32, null=True),
        ),
    ]
