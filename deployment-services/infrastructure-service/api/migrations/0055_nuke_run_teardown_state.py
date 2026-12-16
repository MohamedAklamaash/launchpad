from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0054_custom_domain_cdn_dns"),
    ]

    operations = [
        migrations.AddField(
            model_name="nukerun",
            name="phase",
            field=models.CharField(
                choices=[
                    ("PENDING", "Pending"), ("DESTROYING", "Destroying"), ("SWEEPING", "Sweeping"),
                    ("VERIFYING", "Verifying"), ("ACCESS_REVOKED", "Access Revoked"), ("DELETED", "Deleted"),
                ],
                default="PENDING", max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="nukerun", name="provider", field=models.CharField(blank=True, default="", max_length=20),
        ),
        migrations.AddField(model_name="nukerun", name="options", field=models.JSONField(default=dict)),
        migrations.AddField(model_name="nukerun", name="resources", field=models.JSONField(default=list)),
        migrations.AddField(model_name="nukerun", name="report", field=models.JSONField(default=dict)),
    ]
