from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [("api", "0057_retire_resource_ceilings")]

    operations = [
        migrations.RemoveField("infrastructure", "max_cpu"),
        migrations.RemoveField("infrastructure", "max_memory"),
    ]
