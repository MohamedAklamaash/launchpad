from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0042_infrastructure_created_by_non_owner_under_orgs"),
    ]

    operations = [
        migrations.AddField(
            model_name="scriptapikey",
            name="account_id",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
    ]
