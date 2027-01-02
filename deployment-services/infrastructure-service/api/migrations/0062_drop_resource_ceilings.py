from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [("api", "0061_cloud_action_event")]

    operations = [
        migrations.RemoveField("infrastructure", "max_cpu"),
        migrations.RemoveField("infrastructure", "max_memory"),
    ]
