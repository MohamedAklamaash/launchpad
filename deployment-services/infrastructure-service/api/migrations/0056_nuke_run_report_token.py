from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0055_nuke_run_teardown_state"),
    ]

    operations = [
        migrations.AddField(
            model_name="nukerun", name="report_token_hash",
            field=models.CharField(blank=True, db_index=True, max_length=128, null=True),
        ),
        migrations.AddField(
            model_name="nukerun", name="report_token_expires_at", field=models.DateTimeField(blank=True, null=True),
        ),
    ]
