from django.db import migrations, models


class Migration(migrations.Migration):
    """Per-infrastructure vCPU/memory ceilings are retired. The columns stay (NOT NULL) so code from the
    previous release keeps working during a rolling deploy; new code stops reading and writing them.
    Drop both in a later release."""

    dependencies = [("api", "0059_discovery_snapshot")]

    operations = [
        migrations.AlterField("infrastructure", "max_cpu", models.FloatField(default=0, editable=False)),
        migrations.AlterField("infrastructure", "max_memory", models.FloatField(default=0, editable=False)),
    ]
