from django.db import migrations, models


class Migration(migrations.Migration):
    """Per-infrastructure ceilings are retired; columns stay NOT NULL for rolling deploys. Drop later."""

    dependencies = [("api", "0055_build_context")]

    operations = [
        migrations.AlterField("infrastructure", "max_cpu", models.FloatField(default=0, editable=False)),
        migrations.AlterField("infrastructure", "max_memory", models.FloatField(default=0, editable=False)),
    ]
