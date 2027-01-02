from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("api", "0059_discovery_snapshot")]

    operations = [
        migrations.AlterField("infrastructure", "max_cpu", models.FloatField(default=0, editable=False)),
        migrations.AlterField("infrastructure", "max_memory", models.FloatField(default=0, editable=False)),
    ]
