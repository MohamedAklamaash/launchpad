from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0046_multicloud_provider_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="infrastructure",
            name="provider_credential",
            field=models.TextField(blank=True, editable=False, null=True),
        ),
    ]
