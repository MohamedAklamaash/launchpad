from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [("api", "0056_application_machine_size")]

    operations = [
        migrations.AlterField("infrastructure", "max_cpu", models.FloatField(default=0, editable=False)),
        migrations.AlterField("infrastructure", "max_memory", models.FloatField(default=0, editable=False)),
    ]
