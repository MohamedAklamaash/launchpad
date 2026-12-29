from django.db import migrations


class Migration(migrations.Migration):
    """Drops the retired per-infrastructure ceiling columns. Release application-service and
    infrastructure-service together: code from before the retirement still writes these columns."""

    dependencies = [("api", "0057_retire_resource_ceilings")]

    operations = [
        migrations.RemoveField("infrastructure", "max_cpu"),
        migrations.RemoveField("infrastructure", "max_memory"),
    ]
