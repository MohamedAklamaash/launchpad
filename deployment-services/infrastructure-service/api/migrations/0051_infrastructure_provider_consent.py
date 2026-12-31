from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0050_byo_kubernetes"),
    ]

    operations = [
        migrations.AddField(
            model_name="infrastructure",
            name="provider_consent",
            field=models.JSONField(blank=True, editable=False, null=True),
        ),
    ]
