from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0047_provider_credential"),
    ]

    operations = [
        migrations.AlterField(
            model_name="policyrefreshevent",
            name="account_id",
            field=models.CharField(max_length=64),
        ),
    ]
