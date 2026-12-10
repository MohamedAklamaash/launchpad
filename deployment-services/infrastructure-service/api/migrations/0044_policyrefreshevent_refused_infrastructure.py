from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0043_scriptapikey_account_id"),
    ]

    operations = [
        migrations.AddField(
            model_name="policyrefreshevent",
            name="refused_infrastructure_id",
            field=models.UUIDField(blank=True, null=True),
        ),
    ]
