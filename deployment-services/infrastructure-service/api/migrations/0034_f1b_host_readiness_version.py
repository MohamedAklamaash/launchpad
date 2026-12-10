from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0033_f1b_eks_tls_repatch"),
    ]

    operations = [
        migrations.AddField(
            model_name="infrastructure",
            name="host_readiness_version",
            field=models.PositiveIntegerField(default=0),
        ),
    ]
