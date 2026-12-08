from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0046_organization_id_not_null"),
    ]

    operations = [
        migrations.AddField(
            model_name="application",
            name="last_webhook_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="application",
            name="last_webhook_result",
            field=models.CharField(blank=True, max_length=32, null=True),
        ),
    ]
